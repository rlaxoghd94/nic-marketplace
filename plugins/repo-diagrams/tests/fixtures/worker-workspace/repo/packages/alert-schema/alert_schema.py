import json
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Alert:
    name: str

    @classmethod
    def from_line(cls, line):
        name = json.loads(line)["name"]
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name):
            raise ValueError("name must be a short alert identifier")
        return cls(name=name)
