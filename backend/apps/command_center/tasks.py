from celery import shared_task

@shared_task(name="command_center.smoke_test")
def smoke_test() -> dict:
    return {"status": "ok", "message": "Staging worker executed task"}
