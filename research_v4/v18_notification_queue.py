"""One verified replay for notification planning; never send before EOF."""
from datetime import datetime, timezone, timedelta


def plan_queue(report, batches, delivered, event_builder, day_ms):
    if report.get('schema') != 'EAR.adaptive.v18.1':
        raise ValueError('V18_REPORT_SCHEMA')
    stamp = datetime.fromisoformat(report['asof'])
    if stamp.tzinfo is None or stamp.microsecond % 1000:
        raise ValueError('V18_NOTIFICATION_REPORT_CLOCK')
    latest = (stamp - datetime(1970, 1, 1, tzinfo=timezone.utc)) // timedelta(milliseconds=1)
    tail = None
    queue = {}
    for batch in batches:
        tail = batch['observed_ms']
        r = {'new_decisions': batch['decisions'], 'new_shadows': batch.get('shadows', []),
             'new_alerts': [x for x in batch.get('alerts', []) if latest-x['seen'] <= day_ms]}
        for key, txt in event_builder(r):
            if key not in delivered and (key in queue or len(queue) < 8):
                queue[key] = txt
    if tail is None:
        raise ValueError('V18_NO_VERIFIED_NOTIFICATION_HISTORY')
    if tail != latest:
        raise ValueError('V18_NOTIFICATION_REPORT_LEDGER_MISMATCH')
    return latest, list(queue.items())
