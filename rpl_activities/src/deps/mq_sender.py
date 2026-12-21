import logging
from typing import Annotated
from fastapi import Depends
from celery import Celery
from rpl_activities.src.config import env
from fastapi import HTTPException, status

class MQSender:
    def __init__(self):
        self.celery_app = Celery("rpl_runner", broker=env.QUEUE_URL)

    def send_submission(self, submission_id: int, language_with_version: str):
        message = f"{submission_id} {language_with_version}"
        try:
            # We use send_task because the consumer (runner) is in a different codebase/environment
            # The task name 'process_submission' must match @app.task(name='process_submission') in runner
            self.celery_app.send_task("process_submission", args=[message])
            logging.info(f"Successfully enqueued submission {submission_id} via Celery")
        except Exception as e:
            logging.error(f"Failed to enqueue submission {submission_id} via Celery: {e}")
            raise e

    def waiting_count(self) -> int:
        """Submissions waiting in the queue, not counting the one a worker is grading (unacked)."""
        with self.celery_app.connection_for_write() as connection:
            _, message_count, _ = connection.default_channel.queue_declare(
                queue=self.celery_app.conf.task_default_queue, passive=True
            )
            return message_count

    def close(self):
        # Celery connection is managed by the app instance
        pass


def get_mq_sender():
    # Only creating the sender is guarded: wrapping the yield too would turn any error raised
    # while handling the request into a misleading "queue unavailable" 503.
    try:
        mq_sender = MQSender()
    except Exception as e:
        logging.error(f"Failed to connect to MQ via Celery: {e}")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Message Queue service is currently unavailable. Wait a few seconds and try again."
        )
    yield mq_sender


MQSenderDependency = Annotated[MQSender, Depends(get_mq_sender)]
