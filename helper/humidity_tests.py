import unittest

from helper import humidity


class HumidityTestCase(unittest.TestCase):
    def test_same_temperature_unchanged(self):
        self.assertAlmostEqual(humidity.at_temperature(40.0, 21.0, 21.0), 40.0)

    def test_cooler_room_is_more_humid(self):
        # 40% at 25.5 degrees is about 49.4% at 22 degrees
        self.assertAlmostEqual(humidity.at_temperature(40.0, 25.5, 22.0), 49.4, places=1)

    def test_capped_at_100(self):
        self.assertEqual(humidity.at_temperature(95.0, 30.0, 20.0), 100.0)


if __name__ == "__main__":
    unittest.main()
