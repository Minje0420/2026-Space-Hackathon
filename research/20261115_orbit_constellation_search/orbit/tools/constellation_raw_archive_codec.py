"""Lossless outer-container compaction; scientific member bytes never change.

The frozen gzip producer/verifier remains unchanged. This extension can replace
only an outer gzip transport with xz, preserving the complete uncompressed tar
stream and every original (including native .gz) scientific member. Both the
old and new container identities remain explicit. It supports streaming receipt
verification of gzip or xz; archive membership semantics remain unchanged.
"""
from pathlib import Path
from datetime import datetime, timezone
from contextlib import contextmanager
import argparse, gzip, hashlib, json, lzma, os, subprocess, sys, tarfile, time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from constellation_raw_archive import sha, owned, safe_relative, write_json, MANIFEST

def transcode(root, descriptor, output_archive, output_descriptor, *, xz_executable=None, threads=3):
    root=Path(root).resolve();descriptor=owned(root,descriptor)
    original=json.loads(descriptor.read_text('utf-8-sig'))
    if original.get('codec','gzip')!='gzip':raise ValueError('Only a gzip outer source is transcoded')
    if not 1<=int(threads)<=3:raise ValueError('Use one to three declared xz workers')
    source=owned(root,root/original['archive'])
    output_archive=owned(root,output_archive);output_descriptor=owned(root,output_descriptor)
    if output_archive.exists()or output_descriptor.exists():raise FileExistsError('Use fresh outer-container outputs')
    if sha(source)!=original['sha256']:raise ValueError('Original outer transport changed')
    sidecar=owned(root,root/original['manifest_gzip'])
    if sha(sidecar)!=original['manifest_gzip_sha256']:raise ValueError('Original manifest changed')
    with gzip.open(sidecar,'rb')as stream:manifest=stream.read()
    if hashlib.sha256(manifest).hexdigest()!=original['manifest_bytes_sha256']:raise ValueError('Original manifest bytes differ')
    output_archive.parent.mkdir(parents=True,exist_ok=True);output_descriptor.parent.mkdir(parents=True,exist_ok=True)
    before=(source.stat().st_size,source.stat().st_mtime_ns);started=time.monotonic();identity=hashlib.sha256();count=0
    tool={'implementation':'Python stdlib lzma','threads':1,'command':None}
    if xz_executable:
        executable=Path(xz_executable).resolve()
        version=subprocess.run([str(executable),'--version'],capture_output=True,text=True,check=True)
        command=[str(executable),'--compress','--stdout','--check=crc64','--threads='+str(int(threads)),'-6']
        tool={'implementation':'XZ Utils','executable':str(executable),'executable_sha256':sha(executable),
              'version':version.stdout.strip(),'command':command,'threads':int(threads)}
        with output_archive.open('xb')as target:
            process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=target,stderr=subprocess.PIPE)
            try:
                with gzip.open(source,'rb')as stream:
                    for block in iter(lambda:stream.read(8<<20),b''):
                        identity.update(block);count+=len(block);process.stdin.write(block)
                process.stdin.close();stderr=process.stderr.read();code=process.wait()
                if code:raise RuntimeError('Actual xz process failed: '+str(code)+' '+stderr.decode(errors='replace'))
            except Exception:
                if process.poll()is None:process.terminate();process.wait()
                raise
    else:
        with gzip.open(source,'rb')as stream,output_archive.open('xb')as target:
            with lzma.LZMAFile(target,'wb',format=lzma.FORMAT_XZ,check=lzma.CHECK_CRC64,preset=6)as compressed:
                for block in iter(lambda:stream.read(8<<20),b''):
                    identity.update(block);count+=len(block);compressed.write(block)
    restored=hashlib.sha256();restored_count=0
    with lzma.open(output_archive,'rb')as stream:
        for block in iter(lambda:stream.read(8<<20),b''):restored.update(block);restored_count+=len(block)
    if restored_count!=count or restored.hexdigest()!=identity.hexdigest():raise ValueError('Complete uncompressed tar bytes changed')
    if before!=(source.stat().st_size,source.stat().st_mtime_ns)or sha(source)!=original['sha256']:
        raise ValueError('Original container changed during transcode')
    result=dict(original,archive=output_archive.relative_to(root).as_posix(),sha256=sha(output_archive),
                archive_bytes=output_archive.stat().st_size,codec='xz',
                container_transcode={'status':'passed','scope':'Outer transport encoding only; scientific bytes, native gzip members and all run identities unchanged.',
                    'source_descriptor':descriptor.relative_to(root).as_posix(),'source_descriptor_sha256':sha(descriptor),
                    'source_archive':original['archive'],'source_archive_sha256':original['sha256'],
                    'source_archive_bytes':before[0],'uncompressed_tar_sha256':identity.hexdigest(),
                    'uncompressed_tar_bytes':count,'restored_tar_sha256':restored.hexdigest(),
                    'tool':tool,'created_at_utc':datetime.now(timezone.utc).isoformat(),'elapsed_s':time.monotonic()-started})
    write_json(output_descriptor,result);return result

def archive_evidence_class():
    """Extend only the original archive reader; retain its strict bindings."""
    from constellation_archive_evidence import ArchiveEvidence,CheckedReader,require,load
    class MultiCodecArchiveEvidence(ArchiveEvidence):
        def add_receipt(self,record):
            super().add_receipt(record)
            receipt=load(self.path(record['path']));descriptor=load(self.path(receipt['descriptor']))
            codec=descriptor.get('codec','gzip')
            require(codec in ['gzip','xz'],'Unsupported archive codec')
            if codec=='xz':require(receipt.get('codec')=='xz','XZ requires an actual XZ streaming verification receipt')
            self.archives[descriptor['archive']]['codec']=codec
        @contextmanager
        def open_binary(self,name,expected_sha256=None):
            proof=self.locate(name,expected_sha256)
            if proof['extracted']:
                with self.path(proof['path']).open('rb')as stream:yield stream
                return
            archive=self.archives[proof['archive']];p=archive['path']
            require((p.stat().st_size,p.stat().st_mtime_ns)==archive['stat'],'Archive changed since receipt binding')
            with tarfile.open(p,'r|xz'if archive['codec']=='xz'else'r|gz')as handle:
                for member in handle:
                    safe_relative(member.name);require(member.isfile(),'Nonregular raw member encountered')
                    if member.name!=proof['member']:continue
                    require(member.size==proof['bytes'],'Archived member size differs')
                    reader=CheckedReader(handle.extractfile(member))
                    try:yield reader
                    finally:
                        while reader.read(4<<20):pass
                        require(reader.count==proof['bytes']and reader.hash.hexdigest()==proof['sha256'],'Requested raw member stream corrupt')
                    return
            raise ValueError('Verified archive lost a requested member')
    return MultiCodecArchiveEvidence

def verify(root, descriptor, *, output=None, extract=None, prefixes=()):
    """Same original-member checks as frozen v1, with explicit codec dispatch."""
    root=Path(root).resolve();descriptor=owned(root,descriptor)
    specification=json.loads(descriptor.read_text('utf-8-sig'))
    codec=specification.get('codec','gzip')
    if codec not in ['gzip','xz']:raise ValueError('Unsupported archive codec')
    archive=owned(root,root/specification['archive']);sidecar=owned(root,root/specification['manifest_gzip'])
    if sha(archive)!=specification['sha256']or sha(sidecar)!=specification['manifest_gzip_sha256']:
        raise ValueError('Archive or manifest transfer SHA mismatch')
    with gzip.open(sidecar,'rb')as stream:manifest_bytes=stream.read()
    if hashlib.sha256(manifest_bytes).hexdigest()!=specification['manifest_bytes_sha256']:raise ValueError('Manifest original bytes differ')
    manifest=json.loads(manifest_bytes);expected={}
    for row in manifest['files']:
        safe_relative(row['path'])
        if row['path']in expected or row['path']==MANIFEST:raise ValueError('Duplicate/reserved manifest member')
        expected[row['path']]=row
    if len(expected)!=specification['raw_files']or sum(r['bytes']for r in expected.values())!=specification['uncompressed_member_bytes']:
        raise ValueError('Descriptor raw member counts differ')
    destination=None
    if extract is not None:
        destination=owned(root,extract)
        if destination.exists():raise FileExistsError('Extract into a fresh owned directory')
        destination.mkdir(parents=True)
    for prefix in prefixes:safe_relative(prefix.rstrip('/'))
    seen=set();seen_manifest=False;extracted=0;started=time.monotonic()
    with tarfile.open(archive,'r|xz'if codec=='xz'else'r|gz')as handle:
        for member in handle:
            safe_relative(member.name)
            if not member.isfile():raise ValueError('Only regular raw members permitted')
            stream=handle.extractfile(member)
            if member.name==MANIFEST:
                if seen_manifest or stream.read()!=manifest_bytes:raise ValueError('Internal manifest differs')
                seen_manifest=True;continue
            if member.name in seen or member.name not in expected:raise ValueError('Duplicate/unlisted raw member')
            row=expected[member.name]
            if member.size!=row['bytes']:raise ValueError('Raw member size differs')
            selected=destination is not None and(not prefixes or any(member.name==p.rstrip('/')or member.name.startswith(p.rstrip('/')+'/')for p in prefixes))
            target=None;out=None
            if selected:
                target=owned(destination,destination/member.name);target.parent.mkdir(parents=True,exist_ok=True);out=target.open('xb')
            h=hashlib.sha256();count=0
            try:
                for block in iter(lambda:stream.read(8<<20),b''):
                    h.update(block);count+=len(block)
                    if out is not None:out.write(block)
            finally:
                if out is not None:out.close()
            if count!=row['bytes']or h.hexdigest()!=row['sha256']:raise ValueError('Raw member SHA differs')
            seen.add(member.name);extracted+=int(selected)
            if len(seen)%10000==0:print(json.dumps({'verified_members':len(seen),'total_members':len(expected),'codec':codec,'elapsed_s':time.monotonic()-started}),flush=True)
    if seen!=set(expected)or not seen_manifest:raise ValueError('Missing raw member or manifest')
    if sha(archive)!=specification['sha256']:raise ValueError('Archive changed during verification')
    result={'status':'passed','raw_archive_schema_version':'1.0','storage':'verified_archive_members','scope':manifest['scope'],
            'archive':specification['archive'],'archive_sha256':specification['sha256'],'codec':codec,
            'descriptor':descriptor.relative_to(root).as_posix(),'descriptor_sha256':sha(descriptor),
            'manifest_gzip':specification['manifest_gzip'],'manifest_bytes_sha256':specification['manifest_bytes_sha256'],
            'verified_members':len(seen),'verified_uncompressed_bytes':sum(r['bytes']for r in expected.values()),
            'extracted_members':extracted,'extraction_output':str(destination)if destination else None,'elapsed_s':time.monotonic()-started,
            'interpretation':'Original member bytes actually streamed and hashed. xz changes only the outer transport; archived paths are not asserted to be extracted files.'}
    if output is not None:
        receipt=owned(root,output)
        if receipt.exists():raise FileExistsError('Use a fresh streaming verification receipt')
        write_json(receipt,result)
    return result

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',required=True)
    sub=p.add_subparsers(dest='operation',required=True)
    t=sub.add_parser('transcode');t.add_argument('--descriptor',required=True);t.add_argument('--archive',required=True)
    t.add_argument('--output-descriptor',required=True);t.add_argument('--xz-executable');t.add_argument('--threads',type=int,default=3)
    v=sub.add_parser('verify');v.add_argument('--descriptor',required=True);v.add_argument('--output',required=True)
    v.add_argument('--extract');v.add_argument('--prefix',action='append',default=[])
    a=p.parse_args();root=Path(a.root).resolve()
    if a.operation=='transcode':result=transcode(root,a.descriptor,a.archive,a.output_descriptor,xz_executable=a.xz_executable,threads=a.threads)
    else:result=verify(root,a.descriptor,output=a.output,extract=a.extract,prefixes=a.prefix)
    print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
