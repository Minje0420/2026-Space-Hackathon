"""Tests for illumination enclosures and honest relaxed constellation bounds."""
from pathlib import Path
import sys,unittest,itertools,math
import numpy as np
from scipy.interpolate import CubicSpline
ORBIT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ORBIT/"tools"));sys.path.insert(0,str(ORBIT))
import constellation_bounds as bounds


class ConstellationBoundsTests(unittest.TestCase):
    def test_closed_interval_packing_and_exact600_gap(self):
        self.assertEqual(bounds.packing_upper_bound([[0,1200]]),3)
        self.assertEqual(bounds.packing_upper_bound([[0,599.999],[600,600]]),2)
        self.assertEqual(bounds.packing_upper_bound([[0,599.999]]),1)

    def test_distinct_points_can_be_seen_at_different_times(self):
        rows=[[[0,1]],[[300,301]]]
        self.assertEqual(bounds.relaxed_pass_upper_bound(rows,2),1)
        self.assertEqual(bounds.relaxed_pass_upper_bound(rows,1),1)

    def test_empty_and_insufficient_sites(self):
        self.assertEqual(bounds.relaxed_pass_upper_bound([[],[]],1),0)
        self.assertEqual(bounds.relaxed_pass_upper_bound([[[0,100]],[]],2),0)
        with self.assertRaises(ValueError):bounds.relaxed_pass_upper_bound([],0)

    def test_any_tier_matches_union_packing(self):
        sites=[[[0,50],[1200,1800]],[[200,500],[1800,2300]],[[700,900]]]
        union=[row for s in sites for row in s]
        self.assertEqual(bounds.relaxed_pass_upper_bound(sites,1),bounds.packing_upper_bound(union))

    def test_exhaustive_small_real_schedules_do_not_exceed_relaxation(self):
        events=[(0,0),(1200,0),(300,1),(1500,1),(600,2),(1800,2)]
        passes=[]
        for first,last in itertools.combinations(events,2):
            if first[1]!=last[1] and abs(first[0]-last[0])<600:
                passes.append(tuple(sorted([first[0],last[0]])))
        def real_best(after):
            options=[(a,b) for a,b in passes if a>=after]
            return max([0]+[1+real_best(b+600) for a,b in options])
        solar=[[[0,0],[1200,1200]],[[300,300],[1500,1500]],[[600,600],[1800,1800]]]
        self.assertLessEqual(real_best(0),bounds.relaxed_pass_upper_bound(solar,2))

    def test_grazing_solar_interval_is_retained(self):
        h=lambda t:30.0001-(t-30)**2
        inner,outer=bounds.refine_enclosure(h,0,60,h(0),h(60),60,30,.5)
        self.assertTrue(any(a<=30<=b for a,b in outer))
        self.assertFalse(inner)  # uncertain is retained, never called impossible

    def test_dark_interval_is_certifiably_excluded(self):
        h=lambda t:10-.01*(t-30)**2
        inner,outer=bounds.refine_enclosure(h,0,60,h(0),h(60),.6,30,.5)
        self.assertEqual(inner,[]);self.assertEqual(outer,[])

    def test_midnight_guard_rejects_crossing_illumination(self):
        self.assertFalse(bounds.midnight_is_dark([[100,200]],150))
        self.assertTrue(bounds.midnight_is_dark([[100,200]],1000))

    def test_cubic_direction_rate_bound(self):
        times=np.array([0.,60.,120.]);nodes=np.array([[1e11,0,0],[1e11,6e8,0],[1e11,1.2e9,0]])
        c=CubicSpline(times,nodes,axis=0).c
        upper=bounds.derivative_direction_bounds(c,np.diff(times))
        for t in np.linspace(0,120,121):
            i=min(int(t//60),1);v=np.array([1e11,t*1e7,0]);derivative=np.array([0,1e7,0])
            actual=np.rad2deg(np.linalg.norm(np.cross(v,derivative))/np.linalg.norm(v)**2)
            self.assertLessEqual(actual,upper[i])

    def test_relaxed_sun_threshold_is_monotone(self):
        times=np.array([0.,60.,120.]);angles=np.deg2rad([20.,30.,40.])
        nodes=1.5e11*np.column_stack((np.sin(angles),np.cos(angles),np.zeros(3)))
        c=CubicSpline(times,nodes,axis=0).c;rates=bounds.derivative_direction_bounds(c,np.diff(times))
        curve=bounds.SunCurve(times,c,nodes,[0,0,0],[1,0,0],rates)
        _,high,_=bounds.solar_enclosure(curve,30);_,low,_=bounds.solar_enclosure(curve,25)
        self.assertLessEqual(low[0][0],high[0][0]);self.assertGreaterEqual(low[-1][1],high[-1][1])
        self.assertGreaterEqual(bounds.relaxed_pass_upper_bound([low],1),bounds.relaxed_pass_upper_bound([high],1))

    def test_no_sun_curve_extrapolation(self):
        times=np.array([0.,60.,120.]);nodes=np.tile([1e11,0,0],(3,1));c=CubicSpline(times,nodes,axis=0).c
        curve=bounds.SunCurve(times,c,nodes,[0,0,0],[1,0,0],np.zeros(2))
        with self.assertRaises(ValueError):curve.altitude(-1)

    def test_solar_predicate_matches_frozen_topocentric_geometry(self):
        from src.model import AccessAnalysis
        Frames=bounds.local_frames();frames=Frames("2025-01-01T00:00:00Z")
        facility={"facility_id":"synthetic","latitude_deg":36.,"longitude_deg":127.,"altitude_m":0.}
        times=np.arange(14400.,14641.,60.);sun=frames.sun_itrs(times);c=CubicSpline(times,sun,axis=0).c
        ground,up=Frames.ground(facility);rates=bounds.derivative_direction_bounds(c,np.diff(times))
        curve=bounds.SunCurve(times,c,sun,ground,up,rates)
        original=object.__new__(AccessAnalysis);original._grounds={"synthetic":(ground,up)}
        original.constraints={"off_nadir_max_deg":30,"min_sun_elevation_deg":30}
        spline=CubicSpline(times,sun,axis=0)
        for t in np.arange(14400,14640,17):
            _,_,h=original.geometry(np.array([7e6,0,0]),spline(t),facility)
            self.assertAlmostEqual(curve.altitude(t),float(h),places=11)
        import src.frames as module
        self.assertTrue(Path(module.__file__).resolve().is_relative_to(ORBIT))


if __name__=="__main__":unittest.main()

