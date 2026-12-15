import sys
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / 'ros2_ws' / 'src' / 'mango_bridge'))

from mango_bridge.orchard_safety import home_stability, position_jump_fault


def samples(count=100, dt=0.1, position=(-15.0, 14.0, -0.2), reset=0):
    return [(100.0 + i * dt, position, reset) for i in range(count)]


class HomeStabilityTests(unittest.TestCase):
    def test_requires_long_window_and_enough_samples(self):
        stable, home, reason = home_stability(samples(count=20), (0, 0, 0), 110.0)
        self.assertFalse(stable)
        self.assertIsNone(home)
        self.assertIn('样本不足', reason)

    def test_accepts_stationary_median_home(self):
        rows = samples()
        rows[40] = (rows[40][0], (-15.04, 14.03, -0.18), 0)
        stable, home, reason = home_stability(rows, (0.02, -0.01, 0.01), 110.0)
        self.assertTrue(stable, reason)
        self.assertEqual(home, (-15.0, 14.0, -0.2))
        self.assertEqual(reason, '')

    def test_rejects_axis_peak_to_peak(self):
        rows = samples()
        rows[30] = (rows[30][0], (-14.6, 14.0, -0.2), 0)
        stable, _, reason = home_stability(rows, (0, 0, 0), 110.0)
        self.assertFalse(stable)
        self.assertIn('N位置峰峰值', reason)

    def test_rejects_velocity(self):
        stable, _, reason = home_stability(samples(), (0.3, 0.25, 0.0), 110.0)
        self.assertFalse(stable)
        self.assertIn('速度', reason)

    def test_rejects_reset_counter_change(self):
        rows = samples()
        rows[60] = (rows[60][0], rows[60][1], 1)
        stable, _, reason = home_stability(rows, (0, 0, 0), 110.0)
        self.assertFalse(stable)
        self.assertIn('reset_counter', reason)


class PositionJumpTests(unittest.TestCase):
    def test_normal_fast_flight_passes(self):
        self.assertEqual(position_jump_fault((0, 0, -10), (1, 0, -10), 0.1), '')
        self.assertEqual(position_jump_fault((0, 0, -10), (1.2, 0, -10), 0.1), '')

    def test_large_teleport_latches_fault_text(self):
        fault = position_jump_fault((0, 0, -10), (12, 0, -10), 0.1)
        self.assertIn('jump=12.00m', fault)

    def test_implausible_speed_requires_valid_dt(self):
        self.assertIn('speed=20.0m/s', position_jump_fault((0, 0, 0), (2, 0, 0), 0.1))
        # 极短间隔不参与速度判据，但仍受 8 m 绝对跳变门限约束。
        self.assertEqual(position_jump_fault((0, 0, 0), (2, 0, 0), 0.001), '')
        self.assertIn('jump=9.00m', position_jump_fault((0, 0, 0), (9, 0, 0), 0.001))


if __name__ == '__main__':
    unittest.main()
