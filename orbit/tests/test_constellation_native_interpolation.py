from pathlib import Path
import hashlib,json,sys,unittest,uuid
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from constellation_native_interpolation import NativeHermite5,clean_indices,export_native

class NativeInterpolationTests(unittest.TestCase):
 def test_degree5_and_derivative(self):
  t=np.array([0.,1.5,4.,7.,11.]);coeff=np.array([6.8e6,7000.,-.5,.002,-.00003,.0000001])
  def state(t):
   r=np.polynomial.polynomial.polyval(t,coeff);v=np.polynomial.polynomial.polyval(t,np.arange(1,6)*coeff[1:])
   return np.column_stack([r,2*r,-r,v,2*v,-v])
  query=np.linspace(0,11,71);actual=NativeHermite5(t,state(t)).state(query)
  np.testing.assert_allclose(actual,state(query),rtol=0,atol=2e-7)
 def test_native_knots_exact(self):
  t=np.array([0.,30.,60.,90.]);y=np.arange(24.).reshape(4,6)
  self.assertTrue(np.array_equal(NativeHermite5(t,y).state(t),y))
 def test_circular_orbit(self):
  t=np.arange(0.,901.,30.);q=np.arange(0.,900.,.83);a=6878137.;n=np.sqrt(3.986004418e14/a**3)
  def state(t):return np.column_stack([a*np.cos(n*t),a*np.sin(n*t),np.zeros_like(t),-a*n*np.sin(n*t),a*n*np.cos(n*t),np.zeros_like(t)])
  error=NativeHermite5(t,state(t)).state(q)-state(q)
  self.assertLess(np.linalg.norm(error[:,:3],axis=1).max(),.001)
  self.assertLess(np.linalg.norm(error[:,3:],axis=1).max(),.00001)
 def test_near_duplicates_preserve_endpoints(self):
  t=np.array([0.,.000001,30.,30.0000001,60.,90.,90.00001]);i=clean_indices(t)
  self.assertEqual(i[0],0);self.assertEqual(i[-1],len(t)-1);self.assertTrue(np.all(np.diff(t[i])>=.1))
 def test_no_extrapolation_or_nonfinite(self):
  t=np.array([0.,30.,60.]);s=NativeHermite5(t,np.ones((3,6)))
  for q in [-.000001,60.000001,float('nan')]:
   with self.assertRaises(ValueError):s.state(q)
 def test_malformed_rejected(self):
  for t,y in [(np.array([0.,30.]),np.ones((2,6))),(np.array([0.,0.,60.]),np.ones((3,6))),(np.array([0.,30.,60.]),np.ones((3,3)))]:
   with self.assertRaises(ValueError):NativeHermite5(t,y)
 def test_full_export_chain_and_common_horizon(self):
  base=next(p for p in Path(__file__).resolve().parents if p.name=='20261115_orbit_constellation_search')
  scratch=base/'runtime_tests';scratch.mkdir(exist_ok=True)
  # Keep this tiny explicit numerical-test artifact. Windows managed sandbox
  # may reject TemporaryDirectory's private0700 ACL; no recursivecleanup.
  root=scratch/('native_export_'+uuid.uuid4().hex)/base.name;(root/'control').mkdir(parents=True)
  for name in ['NATIVE_ACCESS_INTERPOLATION_METHOD.json','NATIVE_ACCESS_INTERPOLATION_METHOD.sha256']:
   (root/'control'/name).write_bytes((base/'control'/name).read_bytes())
  a=6878137.;n=np.sqrt(3.986004418e14/a**3)
  def data(t):return np.column_stack([a*np.cos(n*t),a*np.sin(n*t),np.zeros_like(t),-a*n*np.sin(n*t),a*n*np.cos(n*t),np.zeros_like(t)])
  t=np.arange(0.,901.,30.);t2=t.copy();t2[-1]+=.000001
  reports={'sat-A':(t,data(t)),'sat-B':(t2,data(t2))}
  meta,result=export_native(root,reports,root/'export',epoch_utc='2025-01-01T00:00:00Z',source_artifacts={'kind':'synthetic_numerical_test'},duration_s=900.)
  self.assertEqual(meta['duration_s'],900.);self.assertEqual(result['status'],'passed')
  for item in result['checks']:
   self.assertLess(item['position_max_m'],1.);self.assertLess(item['velocity_max_m_s'],.001)
  self.assertTrue((root/'export/interpolation_checks.csv').is_file())
if __name__=='__main__':unittest.main()
