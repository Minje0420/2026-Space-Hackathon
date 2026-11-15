from pathlib import Path
import sys,unittest
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/"tools"))
from constellation_bounds_publication import power_to_bernstein,polynomial_solar_exclusion,site_day_attribution

class BoundsPublicationTests(unittest.TestCase):
    def test_bernstein_hull_encloses_random_polynomials(self):
        rng=np.random.default_rng(1105)
        for _ in range(50):
            power=rng.normal(size=7);coeff=power_to_bernstein(power)
            sampled=np.polynomial.polynomial.polyval(np.linspace(0,1,501),power)
            self.assertGreaterEqual(float(sampled.min()),float(coeff.min())-1e-12)
            self.assertLessEqual(float(sampled.max()),float(coeff.max())+1e-12)
    def test_polynomial_exclusion_and_nonexclusion(self):
        c=np.zeros((4,3));c[3]=[1e11,1e11,0]
        self.assertTrue(polynomial_solar_exclusion(c,np.zeros(3),[0,0,1])["certified_excluded"])
        self.assertFalse(polynomial_solar_exclusion(c,np.zeros(3),[1,0,0])["certified_excluded"])
    def test_solar_attribution_cannot_hide_access_on_dark_day(self):
        row={"sun_threshold_deg":30,"facility_id":"x","date_kst":"2025-01-01","month":"1","site_set":"synthetic","illumination_status":"certified_unavailable"}
        with self.assertRaises(ValueError):site_day_attribution([{"facility_id":"x","date_kst":"2025-01-01","p_count":1}],[row])
        self.assertTrue(site_day_attribution([{"facility_id":"x","date_kst":"2025-01-01","p_count":0}],[row])[0]["zero_due_to_certified_solar_impossibility"])

if __name__=="__main__":unittest.main()

