"""Independent geometric checks of optional free-roll LOS parallel transport."""
from pathlib import Path
import sys
import unittest
from copy import deepcopy

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from _interface.runtime import load_inputs
from _interface.validation import load_json
from src.geometry import Reference, Ephemeris, rotation_minimizing_quaternions
from src.dynamics import quat_rotate, quat_log, quat_multiply, quat_conjugate


def increments(quaternions):
    return np.array([quat_log(quat_multiply(b,quat_conjugate(a)))
                     for a,b in zip(quaternions[:-1],quaternions[1:])])


class MinimumRollTests(unittest.TestCase):
    def test_exact_boresight_orthogonality_and_no_discrete_los_spin(self):
        time=np.linspace(0,2.3,701)
        # A nonplanar unit direction curve, independent of orbit/attitude code.
        direction=np.column_stack([np.cos(time)*np.sin(.7+.2*np.sin(time)),
            np.sin(time)*np.sin(.7+.2*np.sin(time)),np.cos(.7+.2*np.sin(time))])
        q=rotation_minimizing_quaternions(direction)
        for qi,zi in zip(q,direction):
            frame=np.column_stack([quat_rotate(qi,axis) for axis in np.eye(3)])
            np.testing.assert_allclose(frame[:,2],zi,atol=8e-15)
            np.testing.assert_allclose(frame.T@frame,np.eye(3),atol=8e-15)
            self.assertAlmostEqual(float(np.linalg.det(frame)),1.,places=13)
        rotation=increments(q)
        midpoint=direction[:-1]+direction[1:]
        midpoint/=np.linalg.norm(midpoint,axis=1)[:,None]
        # A shortest connecting rotation is orthogonal to both endpoint LOSs.
        self.assertLess(float(np.max(np.abs(np.sum(rotation*midpoint,axis=1)))),2e-15)
        angle=np.arctan2(np.linalg.norm(np.cross(direction[:-1],direction[1:]),axis=1),
                         np.sum(direction[:-1]*direction[1:],axis=1))
        np.testing.assert_allclose(np.linalg.norm(rotation,axis=1),angle,atol=2e-15)

    def test_planar_direction_achieves_analytic_rate_lower_bound(self):
        times=np.linspace(0,40,801)
        speed=.012
        z=np.column_stack([np.sin(speed*times),np.zeros(len(times)),np.cos(speed*times)])
        q=rotation_minimizing_quaternions(z)
        omega=increments(q)/(times[1]-times[0])
        np.testing.assert_allclose(omega,np.tile([0.,speed,0.],(len(omega),1)),atol=8e-14)
        self.assertTrue(np.all(np.sum(q[:-1]*q[1:],axis=1)>=0))

    def test_nonplanar_transport_grid_converges(self):
        def frame(step):
            time=np.linspace(0,3,int(round(3/step))+1)
            z=np.column_stack([np.cos(time)*np.sin(.7+.2*np.sin(1.3*time)),
                              np.sin(time)*np.sin(.7+.2*np.sin(1.3*time)),
                              np.cos(.7+.2*np.sin(1.3*time))])
            return rotation_minimizing_quaternions(z)[-1]
        reference=frame(.001)
        errors=[]
        for step in [.08,.04,.02]:
            candidate=frame(step)
            errors.append(np.linalg.norm(quat_log(quat_multiply(candidate,quat_conjugate(reference)))))
        self.assertGreater(errors[0]/errors[1],3.5)
        self.assertGreater(errors[1]/errors[2],3.5)

    def test_invalid_directions_and_antipodal_jump_are_rejected(self):
        for direction in [np.zeros((2,3)),[[0,0,1],[0,0,-1]],[[0,0,1],[np.nan,0,1]]]:
            with self.assertRaises(ValueError):
                rotation_minimizing_quaternions(direction)
        with self.assertRaises(ValueError):
            rotation_minimizing_quaternions([[1,0,0],[1,.1,0]],initial_x=[1,0,0])

    def test_reference_preserves_default_and_optional_los(self):
        path=ROOT/'examples/model_cases/request_nominal.json'
        request=load_json(path)
        _,data,_=load_inputs(request,path)
        eph=Ephemeris(data['ephemeris'],request['mission']['satellites'][0]['satellite_id'])
        target=request['mission']['facilities'][0]
        default=Reference(eph,target,request['mission'],request['parameters'],time_range=(140.,220.))
        explicit=Reference(eph,target,request['mission'],{**request['parameters'],'roll_reference':'projected_gcrs_north'},time_range=(140.,220.))
        np.testing.assert_array_equal(default.q,explicit.q)
        p=deepcopy(request['parameters']);p['roll_reference']='parallel_transport'
        free=Reference(eph,target,request['mission'],p,time_range=(140.,220.))
        self.assertEqual(free.roll_reference,'parallel_transport')
        for index in [0,50,len(free.t)//2,len(free.t)-1]:
            np.testing.assert_allclose(quat_rotate(free.q[index],[0,0,1]),free.los[index],atol=1e-14)
        self.assertLessEqual(float(np.max(np.linalg.norm(free.omega,axis=1))),
                             float(np.max(np.linalg.norm(default.omega,axis=1)))+1e-8)
        self.assertTrue(free.visible(140.,220.,30.))


if __name__=='__main__':
    unittest.main()
