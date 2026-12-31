import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("api", ["USERS", "ACTIVITIES"])
def test_kubernetes_uses_the_image_that_the_workflow_publishes(api):
    # `kustomize edit set image` only replaces an image that has exactly the same name. With another
    # one, the deploy would ask for an image that nobody publishes.
    workflow = (ROOT / ".github/workflows/google.yaml").read_text()
    registry = re.search(r"REGISTRY_HOSTNAME: (\S+)", workflow)[1]
    name = re.search(rf"IMAGE_{api}_API: (\S+)", workflow)[1]
    deployment = (ROOT / f"kubernetes/deployments/rpl_{api.lower()}_api.yaml").read_text()
    assert re.search(r"image: ([^\s:]+)", deployment)[1] == f"{registry}/rpl2-fiuba/{name}"


def test_the_queues_disk_leaves_out_the_cookie():
    # With fsGroup, Kubernetes makes the files on the disk readable by the group from the second start
    # on, and RabbitMQ refuses to start with a .erlang.cookie like that.
    queue = (ROOT / "kubernetes/deployments/queue.yaml").read_text()
    assert re.search(r"mountPath: (\S+)", queue)[1] == "/var/lib/rabbitmq/mnesia"
