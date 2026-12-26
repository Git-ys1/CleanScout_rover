import unittest
from thermal_runtime import HotspotTrend, assess, thermal_scene_text

CONFIG = {'warning_c': 30, 'danger_c': 45, 'hysteresis_c': 2}

class ThermalTests(unittest.TestCase):
    def frame(self, x, y, maximum):
        values = [22] * 768
        values[y * 32 + x] = maximum
        return assess(values, CONFIG)

    def test_warning_and_hysteresis(self):
        self.assertEqual(assess([22]*768, CONFIG)['level'], 'normal')
        values = [22]*768; values[300] = 31
        self.assertEqual(assess(values, CONFIG)['level'], 'warning')
        values[300] = 29
        self.assertEqual(assess(values, CONFIG, 'warning')['level'], 'warning')
        values[300] = 27
        self.assertEqual(assess(values, CONFIG, 'warning')['level'], 'normal')

    def test_danger_and_invalid_frame(self):
        self.assertEqual(assess([46]*768, CONFIG)['level'], 'danger')
        self.assertEqual(assess([44]*768, CONFIG, 'danger')['level'], 'danger')
        for frame in ([22]*767, [float('nan')]*768, [301]*768):
            with self.assertRaises(ValueError): assess(frame, CONFIG)

    def test_hotspot_location_requires_a_visible_temperature_difference(self):
        self.assertEqual(self.frame(0, 0, 45)['hotspot'], {'x': 0, 'y': 0, 'zone': '左上方'})
        self.assertEqual(self.frame(31, 23, 45)['hotspot'], {'x': 31, 'y': 23, 'zone': '右下方'})
        self.assertEqual(self.frame(16, 12, 45)['hotspot']['zone'], '中央')
        self.assertIsNone(self.frame(31, 23, 22.5)['hotspot'])
        self.assertIsNone(assess([46] * 768, CONFIG)['hotspot'])

    def test_trend_compares_recent_samples_for_the_same_area(self):
        for rate, direction in ((1, 'rising'), (-1, 'falling'), (0.1, 'stable')):
            with self.subTest(direction=direction):
                history = HotspotTrend()
                for index in range(5):
                    self.assertIsNone(history.update(self.frame(5, 12, 40 + rate * index), index * 3))
                reading = self.frame(5, 12, 40 + rate * 5)
                trend = history.update(reading, 15)
                self.assertEqual(trend['direction'], direction)
                self.assertAlmostEqual(trend['deltaC'], 3 * rate)
                self.assertIn('热像画面左侧', thermal_scene_text({**reading, 'trend': trend}))
                self.assertIsNone(history.update(self.frame(29, 12, 80), 18))
                self.assertIsNone(history.update(self.frame(29, 12, 80), 40))
                self.assertIsNone(history.update(assess([22] * 768, CONFIG), 42))
                self.assertEqual(len(history.samples), 0)

    def test_trend_uses_at_most_thirty_seconds(self):
        history = HotspotTrend()
        for second in range(0, 61, 3):
            trend = history.update(self.frame(10, 10, 35 + second / 10), second)
        self.assertEqual(trend, {'direction': 'rising', 'deltaC': 2.4, 'windowSeconds': 30})

if __name__ == '__main__': unittest.main()
