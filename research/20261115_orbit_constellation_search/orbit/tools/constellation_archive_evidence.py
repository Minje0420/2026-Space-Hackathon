"""Storage-aware evidence lookup. An archive member is never an existing file.

Consumes the raw archive verifier's real full-stream receipt. It rechecks the
archive/descriptor/sidecar identity and preserves storage/extraction semantics.
Scientific numerical validation remains the separately recorded server audit.
"""
from pathlib import Path
from contextlib import contextmanager
import csv,gzip,hashlib,io,json,tarfile,sys
from constellation_raw_archive import safe_relative,sha,MANIFEST

class ArchiveEvidenceError(ValueError):pass
class ArchiveEvidencePending(ArchiveEvidenceError):pass
def require(test,message):
    if not test:raise ArchiveEvidenceError(message)
def load(p):return json.loads(Path(p).read_text(encoding='utf-8-sig'))
BASE_AUDIT_SHA='72a49586e701e3efa16b3c8f8c0cc6f54133209e65f5b4e3b17869b3d08a549f'

class CheckedReader(io.RawIOBase):
    def __init__(self,stream):super().__init__();self.stream=stream;self.hash=hashlib.sha256();self.count=0
    def readable(self):return True
    def read(self,size=-1):
        data=self.stream.read(size);self.hash.update(data);self.count+=len(data);return data
    def readinto(self,target):
        data=self.read(len(target));target[:len(data)]=data;return len(data)

class ArchiveEvidence:
    def __init__(self,root,receipts,extracted_aliases=None):
        self.root=Path(root).resolve();self.members={};self.archives={};self.aliases=extracted_aliases or {}
        require(self.root.name=='20261115_orbit_constellation_search','Only new study root')
        for record in receipts:self.add_receipt(record)
    def path(self,name):
        if isinstance(name,Path)and name.is_absolute():
            require(name.resolve().is_relative_to(self.root),'External evidence path');relative=name.resolve(strict=False).relative_to(self.root).as_posix()
        else:relative=str(name)
        safe_relative(relative);p=self.root/relative
        for node in [p,*p.parents]:
            if node==self.root:break
            require(not node.is_symlink()and not getattr(node,'is_junction',lambda:False)(),'Linked evidence path')
        return p
    def add_receipt(self,record):
        p=self.path(record['path'])
        if not p.is_file():raise ArchiveEvidencePending('Archive verifier receipt not returned')
        require(sha(p)==record['sha256'],'Archive verifier receipt changed');receipt=load(p)
        require(receipt['status']=='passed'and receipt['storage']=='verified_archive_members','Actual streaming verifier did not pass')
        descriptor=self.path(receipt['descriptor'])
        if not descriptor.is_file():raise ArchiveEvidencePending('Archive descriptor not returned')
        require(sha(descriptor)==receipt['descriptor_sha256'],'Archive descriptor changed');d=load(descriptor)
        archive=self.path(d['archive']);sidecar=self.path(d['manifest_gzip'])
        if not archive.is_file()or not sidecar.is_file():raise ArchiveEvidencePending('Archive or sidecar not returned')
        require(sha(archive)==d['sha256']==receipt['archive_sha256'],'Archive bytes differ from actual streamed receipt')
        require(sha(sidecar)==d['manifest_gzip_sha256'],'Archive sidecar changed')
        with gzip.open(sidecar,'rb')as stream:payload=stream.read()
        require(hashlib.sha256(payload).hexdigest()==d['manifest_bytes_sha256']==receipt['manifest_bytes_sha256'],'Manifest original byte identity differs')
        manifest=json.loads(payload);rows=manifest['files'];require(len(rows)==d['raw_files']==receipt['verified_members'],'Verified member count mismatch')
        require(sum(row['bytes']for row in rows)==d['uncompressed_member_bytes']==receipt['verified_uncompressed_bytes'],'Verified original byte count mismatch')
        require(d['archive']==receipt['archive']and d['manifest_gzip']==receipt['manifest_gzip'],'Receipt archive locator mismatch')
        names=set();proof={'archive':d['archive'],'archive_sha256':d['sha256'],'descriptor':receipt['descriptor'],'descriptor_sha256':receipt['descriptor_sha256'],'stream_verification_receipt':p.relative_to(self.root).as_posix(),'stream_verification_receipt_sha256':record['sha256']}
        self.archives[d['archive']]={'path':archive,'sha256':d['sha256'],'stat':(archive.stat().st_size,archive.stat().st_mtime_ns),'proof':proof}
        for row in rows:
            name=row['path'];safe_relative(name);require(name not in names and name!=MANIFEST,'Duplicate/reserved archive manifest member');names.add(name)
            require(isinstance(row['bytes'],int)and row['bytes']>=0,'Invalid original member size')
            value={'original_path':name,'sha256':row['sha256'],'bytes':row['bytes'],'storage':'archive_member','extracted':False,'member':name,**proof}
            if name in self.members:require((value['sha256'],value['bytes'])==(self.members[name]['sha256'],self.members[name]['bytes']),'Conflicting original bytes under same archive path')
            else:self.members[name]=value
    def locate(self,name,expected_sha256=None):
        path=self.path(name);relative=path.relative_to(self.root).as_posix();stored=self.members.get(relative)
        expected=expected_sha256 or(stored['sha256']if stored else None)
        actual=path
        alias=self.aliases.get(relative)
        if not actual.is_file()and alias:
            actual=self.path(alias['path']);require(alias['sha256']==expected,'Extraction alias does not match original identity')
        if actual.is_file():
            value=sha(actual);require(expected is None or value==expected,'Existing/extracted evidence differs from original bytes: '+relative)
            return {'original_path':relative,'path':actual.relative_to(self.root).as_posix(),'sha256':value,'bytes':actual.stat().st_size,'storage':'extracted_file','extracted':True}
        if stored:
            require(expected is None or stored['sha256']==expected,'Archived artifact SHA differs from scientific source manifest')
            return dict(stored)
        raise ArchiveEvidencePending('Neither extracted file nor verified archive member exists: '+relative)
    def artifacts(self,records,base=None):
        base=Path(base or self.root);proofs=[]
        for row in records:proofs.append(self.locate((base/row['path'])if not Path(row['path']).is_absolute()else Path(row['path']),row['sha256']))
        return {'status':'passed','actual_files':sum(v['extracted']for v in proofs),'archived_not_extracted':sum(not v['extracted']for v in proofs),'records':proofs,'scientific_reanalysis_on_PC':False}
    def require_extracted_json(self,name,expected_sha256=None):
        proof=self.locate(name,expected_sha256)
        if not proof['extracted']:raise ArchiveEvidencePending('Report numeric JSON must actually be extracted: '+proof['original_path'])
        return load(self.path(proof['path']))
    @contextmanager
    def open_binary(self,name,expected_sha256=None):
        proof=self.locate(name,expected_sha256)
        if proof['extracted']:
            with self.path(proof['path']).open('rb')as stream:yield stream
            return
        archive=self.archives[proof['archive']];p=archive['path'];require((p.stat().st_size,p.stat().st_mtime_ns)==archive['stat'],'Archive changed since receipt binding')
        with tarfile.open(p,'r|gz')as handle:
            for member in handle:
                safe_relative(member.name);require(member.isfile(),'Nonregular member encountered')
                if member.name!=proof['member']:continue
                require(member.size==proof['bytes'],'Archived member size differs from manifest');reader=CheckedReader(handle.extractfile(member))
                try:yield reader
                finally:
                    while reader.read(4*1024*1024):pass
                    require(reader.count==proof['bytes']and reader.hash.hexdigest()==proof['sha256'],'Actual requested member stream is corrupt')
                return
        raise ArchiveEvidenceError('Verified archive lost requested member')
    def current_archives(self):
        for value in self.archives.values():require(sha(value['path'])==value['sha256'],'Archive changed during evidence audit')
        return {'status':'passed','archives':len(self.archives),'members':len(self.members),'actual_files_not_faked':True}

def export_gmat_cases(audit,output):
    """After a real server Audit.run(), bind only actually parsed cached cases.

    No numerical producer is run. Empty/unperformed caches are rejected. The
    frozen base auditor is the recorded parser; archive transport is separate.
    """
    source=Path(sys.modules['constellation_completion_audit'].__file__)
    require(sha(source)==BASE_AUDIT_SHA,'Unexpected frozen base numerical auditor')
    if not audit.gmat_cache:raise ArchiveEvidencePending('No actual GMAT raw numerical checks were performed')
    records={}
    for (locator,expected),result in audit.gmat_cache.items():
        folder=Path(locator);require(folder.resolve().is_relative_to(audit.root),'Case outside audited root')
        case=load(folder/'CASE_COMPLETED.json');compression={}
        if(folder/'RAW_COMPRESSION.json').is_file():compression={r['raw_path']:r for r in load(folder/'RAW_COMPRESSION.json')['files']}
        require('server_certificate'not in result,'Do not re-export returned proof as a new server numerical parse')
        require(result['status']=='passed'and result['execution_exit_code']==0 and result['case_id']==case['case_id']and result['source_case_sha256']==sha(folder/'CASE_COMPLETED.json'),'Actual cached parser result identity mismatch')
        bindings=[]
        for row in case['raw_outputs']:
            p=folder/row['path'];original=(folder.relative_to(audit.root)/row['path']).as_posix()
            if p.is_file():require(sha(p)==row['sha256'],'Parsed raw file changed');bindings.append({'original_raw_path':original,'original_raw_sha256':row['sha256'],'stored_path':original,'stored_sha256':row['sha256'],'compression':'none'})
            else:
                c=compression.get(row['path']);require(c is not None and c['raw_sha256']==row['sha256'],'Parsed raw compression identity absent');p=folder/c['gzip_path'];require(p.is_file()and sha(p)==c['gzip_sha256'],'Parsed compressed raw changed')
                bindings.append({'original_raw_path':original,'original_raw_sha256':row['sha256'],'stored_path':p.relative_to(audit.root).as_posix(),'stored_sha256':c['gzip_sha256'],'compression':'lossless_gzip_previously_decompressed_and_numerically_checked_on_server'})
        metadata=[{'path':p.relative_to(audit.root).as_posix(),'sha256':sha(p)}for name in ['CASE_COMPLETED.json','configuration.json','request.json','execution.json','propagate.script','gmat_startup_isolated.txt','RAW_COMPRESSION.json']if(p:=folder/name).is_file()]
        entry={'case_id':case['case_id'],'case_path':folder.relative_to(audit.root).as_posix(),'run_id':case['run_id'],'status':'passed','expected_duration_s':expected,'parsed_result':result,'metadata':metadata,'raw_bindings':bindings}
        if entry['case_path']in records:require(records[entry['case_path']]['parsed_result']==result,'Conflicting cache result under same actual case')
        records[entry['case_path']]=entry
    output=Path(output);require(output.resolve().is_relative_to(audit.root)and not output.exists(),'New certificate output inside root required');output.parent.mkdir(parents=True,exist_ok=True)
    value={'certificate_schema_version':'1.0','status':'passed','scope':'actual_server_GMAT_parser_and_lineage_not_PC_numerical_reanalysis','audit_source_sha256':BASE_AUDIT_SHA,'case_count':len(records),'cases':list(records.values()),'limitations':['Exact returned bytes bind to these actual server numerical checks; no independent propagation is added.','Target misses/physical model limitations are unchanged.']}
    with output.open('x',encoding='utf8')as f:json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write('\n')
    return value

def storage_aware_audit_class(base_class):
    """Adapter only: raw artifact inventories/CSV streams may reside in archives.

    JSON numerical sources and gmat_case numerical checks keep the base strict
    behavior. A server scientific audit is combined separately; this adapter
    does not turn an unperformed local numerical parse into a passed test.
    """
    pending_type=getattr(sys.modules[base_class.__module__],'PendingEvidence',ArchiveEvidencePending)
    class StorageAwareAudit(base_class):
        def __init__(self,*args,archive_storage=None,server_gmat_certificate=None,**kwargs):
            super().__init__(*args,**kwargs);self.archive_storage=archive_storage;self.server_gmat_certificate=server_gmat_certificate;self.server_case_index=None
        def artifacts(self,items,base=None):
            if self.archive_storage is None:return super().artifacts(items,base)
            if not items:raise ArchiveEvidenceError('Empty required artifact inventory')
            try:
                normalized=[dict(row,path=self.path(row['path'],base).resolve(strict=False).relative_to(self.root).as_posix())for row in items]
                return self.archive_storage.artifacts(normalized,self.root)
            except ArchiveEvidencePending as exc:raise pending_type(str(exc))from exc
        def csv(self,path):
            p=self.path(path)
            if p.is_file()or self.archive_storage is None:return super().csv(path)
            try:
                with self.archive_storage.open_binary(p)as stream:return list(csv.DictReader(io.TextIOWrapper(stream,encoding='utf-8-sig',newline='')))
            except ArchiveEvidencePending as exc:raise pending_type(str(exc))from exc
        def gmat_case(self,folder,expected_duration_s=None):
            if self.server_gmat_certificate is None:return super().gmat_case(folder,expected_duration_s)
            require(self.archive_storage is not None,'Archive storage required for returned server numerical proof')
            certificate_ref=self.server_gmat_certificate
            try:certificate=self.archive_storage.require_extracted_json(certificate_ref['path'],certificate_ref['sha256'])
            except ArchiveEvidencePending as exc:raise pending_type(str(exc))from exc
            require(certificate['status']=='passed'and certificate['audit_source_sha256']==BASE_AUDIT_SHA and certificate['scope']=='actual_server_GMAT_parser_and_lineage_not_PC_numerical_reanalysis','Wrong actual server numerical certificate')
            index={r['case_path']:r for r in certificate['cases']};require(len(index)==certificate['case_count'],'Duplicate/incomplete server cases')
            folder=self.path(folder);key=folder.relative_to(self.root).as_posix()
            if key not in index:raise pending_type('No actual server raw numerical record for '+key)
            row=index[key];metadata={r['path']:r for r in row['metadata']};proofs=[]
            def locate(path,digest):
                try:return self.archive_storage.locate(path,digest)
                except ArchiveEvidencePending as exc:raise pending_type(str(exc))from exc
            for item in row['metadata']:proofs.append(locate(item['path'],item['sha256']))
            values={}
            for name in ['CASE_COMPLETED.json','configuration.json','request.json','execution.json']:
                path=key+'/'+name
                try:values[name]=self.archive_storage.require_extracted_json(path,metadata[path]['sha256'])
                except ArchiveEvidencePending as exc:raise pending_type(str(exc))from exc
            result=row['parsed_result'];case=values['CASE_COMPLETED.json'];config=values['configuration.json'];request=values['request.json'];execution=values['execution.json']
            require(case['case_id']==row['case_id']==result['case_id']and case['run_id']==row['run_id']==request['run_id']==config['run_id']==result['run_id'],'Returned server source case/run lineage differs')
            require(config==result['config']and request==result['request']and execution['exit_code']==0 and result['execution_exit_code']==0,'Returned numerical metadata differs from actually parsed source')
            require(result['source_case_sha256']==metadata[key+'/CASE_COMPLETED.json']['sha256'],'CASE bytes not bound to actual parser result')
            require(len(row['raw_bindings'])==len(case['raw_outputs']),'Returned raw report count mismatch')
            rawexpected={key+'/'+r['path']:r['sha256']for r in case['raw_outputs']}
            require({r['original_raw_path']for r in row['raw_bindings']}==set(rawexpected),'Missing/duplicate original raw report binding')
            for binding in row['raw_bindings']:
                require(rawexpected[binding['original_raw_path']]==binding['original_raw_sha256'],'Original raw SHA differs from actual CASE')
                proofs.append(locate(binding['stored_path'],binding['stored_sha256']))
            if expected_duration_s is not None:require(all(abs(v['elapsed_s']-expected_duration_s)<=.001 for v in result['terminal'].values()),'Actual server numerical horizon shorter than requested')
            answer=dict(result,raw_numerical_validation_location='server',local_raw_numerical_reanalysis=False,returned_evidence_storage=proofs,server_certificate=certificate_ref)
            self.gmat_cache[(str(folder),expected_duration_s)]=answer;return answer
    return StorageAwareAudit
