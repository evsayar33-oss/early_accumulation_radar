import unittest
from datetime import datetime, timezone
from research_v4.v18_notification_queue import plan_queue

DAY = 86400000
LATEST = 1796900000000
REPORT = {'schema': 'EAR.adaptive.v18.1', 'asof': datetime.fromtimestamp(LATEST/1000, timezone.utc).isoformat()}


def events(r):
    return [(x['id'], x['text']) for key in ('new_decisions', 'new_shadows', 'new_alerts') for x in r[key]]


def batch(stamp, decisions=(), alerts=(), shadows=()):
    return {'observed_ms': stamp, 'decisions': list(decisions), 'alerts': list(alerts), 'shadows': list(shadows)}


def old_queue(batches, delivered):
    latest = batches[-1]['observed_ms']
    queue = {}
    for b in batches:
        r = {'new_decisions': b['decisions'], 'new_shadows': b.get('shadows', []),
             'new_alerts': [x for x in b.get('alerts', []) if latest-x['seen'] <= DAY]}
        for k, v in events(r):
            if k not in delivered and (k in queue or len(queue)<8):
                queue[k] = v
    return latest, list(queue.items())


class NotificationQueueTests(unittest.TestCase):
    def test_exact_parity_limit_expiry_receipts_and_update(self):
        rows = [batch(LATEST-DAY-1, alerts=[{'id':'expired','text':'x','seen':LATEST-DAY-1}]),
                batch(LATEST-DAY, alerts=[{'id':'edge','text':'edge','seen':LATEST-DAY}],
                      decisions=[{'id':str(i),'text':str(i)} for i in range(10)]),
                batch(LATEST, shadows=[{'id':'1','text':'updated'}])]
        delivered={'0':LATEST}
        self.assertEqual(plan_queue(REPORT, iter(rows), delivered, events, DAY), old_queue(rows, delivered))
        self.assertEqual(len(plan_queue(REPORT, iter(rows), delivered, events, DAY)[1]),8)

    def test_mismatch_and_empty_fail_closed(self):
        for rows in ([], [batch(LATEST-1)], [batch(LATEST+1)]):
            with self.assertRaises(ValueError):
                plan_queue(REPORT, iter(rows), {}, events, DAY)

    def test_corruption_after_first_event_propagates(self):
        def bad():
            yield batch(LATEST, decisions=[{'id':'x','text':'x'}])
            raise ValueError('hash chain corrupt')
        with self.assertRaisesRegex(ValueError,'hash chain corrupt'):
            plan_queue(REPORT, bad(), {}, events, DAY)

    def test_bad_report_clock(self):
        for stamp in ('2026-12-10T00:00:00', '2026-12-10T00:00:00.000001+00:00'):
            with self.assertRaisesRegex(ValueError,'REPORT_CLOCK'):
                plan_queue({**REPORT,'asof':stamp}, [], {}, events, DAY)


if __name__ == '__main__':
    unittest.main()
