import unittest

from tempconv import celsius_to_fahrenheit, fahrenheit_to_celsius


class TempConvTests(unittest.TestCase):
    def test_freezing_point(self):
        self.assertEqual(celsius_to_fahrenheit(0), 32)

    def test_round_trip(self):
        self.assertAlmostEqual(fahrenheit_to_celsius(celsius_to_fahrenheit(37)), 37)


if __name__ == "__main__":
    unittest.main()
