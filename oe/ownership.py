"""Field ownership matrix: who owns a field, how conflicts resolve, where values are written back."""

from dataclasses import dataclass

import yaml

OWNER_WINS = "owner_wins"
FILL_ONLY = "fill_only"
NEVER = "never"
VALID_CONFLICTS = {OWNER_WINS, FILL_ONLY, NEVER}

WILDCARD = "*"


class OwnershipError(ValueError):
    """Malformed ownership.yaml."""


@dataclass(frozen=True)
class Rule:
    priority: tuple[str, ...]
    write_to: tuple[str, ...] = ()
    conflict: str = OWNER_WINS

    def owner_for(self, sources: set[str]) -> str | None:
        for source in self.priority:
            if source in sources:
                return source
        return None

    def targets_for(self, source: str) -> tuple[str, ...]:
        return tuple(target for target in self.write_to if target != source)


class Ownership:
    def __init__(self, tables: dict[str, dict[str, Rule]], dedupe: dict | None = None):
        self.tables = tables
        self.dedupe = dedupe or {}

    @classmethod
    def load(cls, path: str) -> "Ownership":
        try:
            with open(path, encoding="utf-8") as handle:
                raw = yaml.safe_load(handle)
        except FileNotFoundError as e:
            raise OwnershipError(f"ownership 文件不存在: {path}") from e
        if not isinstance(raw, dict):
            raise OwnershipError("ownership 顶层必须是对象")

        tables: dict[str, dict[str, Rule]] = {}
        for table, fields in raw.items():
            if table in ("version", "dedupe"):
                continue
            if not isinstance(fields, dict):
                raise OwnershipError(f"ownership.{table} 必须是对象")
            parsed: dict[str, Rule] = {}
            for field, spec in fields.items():
                parsed[field] = cls._parse_rule(table, field, spec)
            tables[table] = parsed

        dedupe = raw.get("dedupe") or {}
        if not isinstance(dedupe, dict):
            raise OwnershipError("ownership.dedupe 必须是对象")
        return cls(tables, dedupe)

    @staticmethod
    def _parse_rule(table: str, field: str, spec) -> Rule:
        if not isinstance(spec, dict):
            raise OwnershipError(f"ownership.{table}.{field} 必须是对象")
        priority = spec.get("priority")
        if not isinstance(priority, list) or not priority or not all(isinstance(s, str) for s in priority):
            raise OwnershipError(f"ownership.{table}.{field}.priority 必须是非空字符串数组")
        write_to = spec.get("write_to") or []
        if not isinstance(write_to, list) or not all(isinstance(s, str) for s in write_to):
            raise OwnershipError(f"ownership.{table}.{field}.write_to 必须是字符串数组")
        conflict = spec.get("conflict", OWNER_WINS)
        if conflict not in VALID_CONFLICTS:
            raise OwnershipError(f"ownership.{table}.{field}.conflict 非法: {conflict}")
        return Rule(tuple(priority), tuple(write_to), conflict)

    def rule(self, table: str, field: str) -> Rule | None:
        fields = self.tables.get(table)
        if not fields:
            return None
        return fields.get(field) or fields.get(WILDCARD)

    def decide(
        self,
        table: str,
        field: str,
        stored,
        stored_source: str | None,
        incoming,
        incoming_source: str,
    ) -> bool:
        """Whether `incoming` should replace `stored`."""
        if incoming is None:
            return False
        rule = self.rule(table, field)
        if rule is None:
            return stored is None
        if rule.conflict == NEVER:
            return False
        if stored is None:
            return True
        if rule.conflict == FILL_ONLY:
            return False
        return rule.owner_for({stored_source, incoming_source}) == incoming_source

    def targets(self, table: str, field: str, source: str) -> tuple[str, ...]:
        rule = self.rule(table, field)
        return rule.targets_for(source) if rule else ()

    def dedupe_config(self, table: str) -> dict:
        config = self.dedupe.get(table) or {}
        return {
            "tolerance_seconds": config.get("tolerance_seconds", 90),
            "duration_tolerance_pct": config.get("duration_tolerance_pct", 5),
        }
