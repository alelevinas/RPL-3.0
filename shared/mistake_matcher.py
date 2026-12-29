import re
import json
import os

_HERE = os.path.dirname(os.path.abspath(__file__))


class MistakeMatcher:
    # Next to this file, not relative to the working directory, which differs between the API
    # image (/), local runs and tests.
    def __init__(
        self,
        schema_path=os.path.join(_HERE, "mistake_schema.json"),
        patterns_path=os.path.join(_HERE, "mistake_patterns.json"),
    ):
        self.schema_path = schema_path
        self.patterns_path = patterns_path
        self.patterns = self._load_patterns()

    def _load_patterns(self):
        if not os.path.exists(self.patterns_path):
            return []
        with open(self.patterns_path, 'r') as f:
            return json.load(f)

    def match(self, language, output, exit_code=None):
        """
        Matches Runner output against patterns and returns a list of hints.
        """
        hints = []
        for p in self.patterns:
            if p["language"] != language:
                continue
            pattern, expected_exit_code = p.get("pattern"), p.get("exit_code")
            if pattern and not re.search(pattern, output):
                continue
            if expected_exit_code is not None and expected_exit_code != exit_code:
                continue
            hints.append({"id": p.get("id"), "hint": p.get("hint"), "category": p.get("category", "unknown")})
        return hints
