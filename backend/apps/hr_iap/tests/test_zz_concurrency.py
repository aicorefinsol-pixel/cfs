import threading

import pytest
from django.db import connection

from apps.hr_iap import rotation
from apps.hr_iap.models import RotationBatch
from apps.leads.models import Lead


def ids(rms):
    return [r.pk for r in rms]


@pytest.mark.django_db(transaction=True)
def test_concurrent_commits_assign_once(submitted, dme, rms):
    rotation.accept_handover(actor=dme, event_id=submitted.pk)
    pre = rotation.preview(actor=dme, event_id=submitted.pk, rm_ids=ids(rms))
    results, errors = [], []

    def go():
        try:
            results.append(
                rotation.commit(
                    actor=dme, event_id=submitted.pk, rm_ids=ids(rms), token=pre["token"]
                )
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            connection.close()

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors
    assert Lead.objects.count() == 3 and RotationBatch.objects.count() == 1
