"""OmniCloudMask 어댑터 시험: 가짜 예측 함수로 축소·자르기·운량 계산·CloudBook을 확인 (가중치 불필요)."""
import unittest

import numpy as np

from src.cloud_ocm import CloudBook, OmniCloudJudge, downsample, roi_fractions


def fake_predict(img):
    """NIR(3번째 밴드)이 0.5보다 밝으면 두꺼운 구름, 0.35~0.5면 얇은 구름이라고 하는 가짜 모델."""
    nir = img[2]
    m = np.zeros(nir.shape, np.uint8)
    m[nir > 0.35] = 2
    m[nir > 0.5] = 1
    return m[None]


class CloudTests(unittest.TestCase):
    def test_downsample_mean(self):
        a = np.arange(16, dtype=np.float32).reshape(1, 4, 4)
        d, g = downsample(a, 10.0, 20.0)
        self.assertEqual(d.shape, (1, 2, 2)); self.assertEqual(g, 20.0)
        self.assertAlmostEqual(float(d[0, 0, 0]), (0+1+4+5)/4)

    def test_roi_fraction(self):
        m = np.zeros((1, 100, 100), np.uint8); m[0, :, 50:] = 1
        f = roi_fractions(m, (50, 50), 100.0, 2000.0)      # 41x41 화소 창, 오른쪽 21열이 구름
        self.assertAlmostEqual(f['thick'], 21/41, places=6)

    def test_judge_target_under_cloud_bank(self):
        img = np.full((3, 1200, 1200), 0.1, np.float32)    # 10 m, 12 km
        img[2, :, 600:] = 0.8                               # 동쪽 절반 두꺼운 구름
        j = OmniCloudJudge(fake_predict, judge_gsd_m=50.0)
        west = j.judge(img, 10.0, (600, 200)); east = j.judge(img, 10.0, (600, 1000))
        self.assertEqual(west['judge_gsd_m'], 50.0)
        self.assertLess(west['cloud_fraction'], east['cloud_fraction'])
        self.assertGreater(east['cloud_fraction'], 0.5)

    def test_cloudbook_ages_out(self):
        b = CloudBook()
        b.put('a', 100.0, {'cloud_fraction': 0.7})
        self.assertEqual(b.cloud_fn('a', 700.0), 0.7)       # 10분 = 600 s 까지는 사용
        self.assertIsNone(b.cloud_fn('a', 700.1))           # 10분 지나면 모름 → 찍으러 감
        self.assertIsNone(b.cloud_fn('b', 200.0))
        b.put('a', 50.0, {'cloud_fraction': 0.1})           # 더 오래된 판단은 무시
        self.assertEqual(b.cloud_fn('a', 200.0), 0.7)


if __name__ == '__main__':
    unittest.main()
