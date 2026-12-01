import ast
import json
from pathlib import Path


ROOT = Path(__file__).parents[2]


def _selectors():
    tree = ast.parse((ROOT / "artemis/knowledge/hunonic_selectors.py").read_text())
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if any(isinstance(target, ast.Name) and target.id == "SELECTORS" for target in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError("SELECTORS not found")


def test_every_hunonic_kb_workflow_has_a_test_id_contract():
    workflow_ids = {
        workflow["id"]
        for filename in ("workflows.json", "device-action-workflows.json")
        for workflow in json.loads((ROOT / "kb" / filename).read_text())
    }
    missing = workflow_ids - _selectors().keys()
    assert not missing, f"KB workflows without a Test ID contract: {sorted(missing)}"


def test_selectors_never_use_coordinates():
    for workflow_id, contract in _selectors().items():
        assert not any(char.isdigit() for char in contract.split("-")[0]), workflow_id
        assert "bounds" not in contract.casefold(), workflow_id
