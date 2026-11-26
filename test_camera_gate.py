import unittest

from camera_worker import LockedPresenceGate


class LockedPresenceGateTests(unittest.TestCase):
    def candidate(self, track_id, area=1000, distance=10):
        return (track_id, area, distance)

    def test_locks_first_target_and_ignores_extra_people(self):
        gate = LockedPresenceGate(arrival=1.0, departure=3.0)
        call_id = 'call-12345678'

        # Person 1 is the largest/front candidate and becomes locked.
        self.assertIsNone(gate.observe(
            call_id, 'called',
            [self.candidate(1, 5000, 5), self.candidate(2, 3000, 3)],
            0.0,
        ))
        self.assertEqual(gate.locked_track_id, 1)

        # Person 2/3 can remain in the same ROI; only target 1 arms service.
        self.assertEqual(gate.observe(
            call_id, 'called',
            [self.candidate(1, 5000, 5), self.candidate(2, 6000, 1), self.candidate(3, 7000, 1)],
            1.1,
        ), 'arrived')
        self.assertEqual(gate.locked_track_id, 1)

        # Target 1 leaves, but people 2/3 remain. They must NOT keep the old
        # service active and must NOT replace target 1 mid-call.
        self.assertIsNone(gate.observe(
            call_id, 'serving',
            [self.candidate(2, 6000, 1), self.candidate(3, 7000, 1)],
            2.0,
        ))
        self.assertIsNone(gate.observe(
            call_id, 'serving',
            [self.candidate(2, 6000, 1), self.candidate(3, 7000, 1)],
            3.0,
        ))
        self.assertIsNone(gate.observe(
            call_id, 'serving',
            [self.candidate(2, 6000, 1), self.candidate(3, 7000, 1)],
            4.9,
        ))
        self.assertEqual(gate.observe(
            call_id, 'serving',
            [self.candidate(2, 6000, 1), self.candidate(3, 7000, 1)],
            5.1,
        ), 'departed')

    def test_new_call_can_lock_next_person(self):
        gate = LockedPresenceGate(arrival=1.0, departure=3.0)
        gate.observe('call-old-123', 'called', [self.candidate(10)], 0.0)
        self.assertEqual(gate.locked_track_id, 10)

        gate.observe('call-new-456', 'called', [self.candidate(20)], 0.2)
        self.assertEqual(gate.locked_track_id, 20)

    def test_unarmed_passerby_lock_can_be_released(self):
        gate = LockedPresenceGate(
            arrival=2.0, departure=3.0, prearrival_release=0.5
        )
        call_id = 'call-12345678'
        gate.observe(call_id, 'called', [self.candidate(9)], 0.0)
        self.assertEqual(gate.locked_track_id, 9)
        gate.observe(call_id, 'called', [], 0.1)
        gate.observe(call_id, 'called', [], 0.7)
        self.assertIsNone(gate.locked_track_id)


if __name__ == '__main__':
    unittest.main()
