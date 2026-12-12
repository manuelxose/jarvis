"""Capability-aware model routing: which tier answers a turn, under which routing mode.

Tiers are provider roles from ``models.providers[].role``: ``conversation`` (fast cloud, DeepSeek Flash),
``reasoning`` (DeepSeek V4 Pro, measured 18/20 on multi-step questions against Flash's 13/20 for +0.2 s of
first token; see docs/bench) and ``local`` (Ollama). Tier 0 (deterministic commands) and tier 4 (agents)
never reach a model: the router and the task scheduler own them.

A mode reorders the same providers; switching modes changes nothing but the order, so it applies on the
next turn without a restart. The decision is published (``model.route``) without the user's words.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Iterable, Optional, Sequence

from jarvis.adapters.models.fallback import ProviderChain
from jarvis.application.routing import normalize
from jarvis.core.contracts import TurnContext

logger = logging.getLogger("jarvis.model_routing")

ROLES = ("conversation", "reasoning", "local")

# mode -> Spanish label, provider-role order for a plain turn, and for a turn that needs reasoning.
MODES: dict[str, tuple[str, tuple[str, ...], tuple[str, ...]]] = {
    "automatic": ("automático", ("conversation", "local"), ("reasoning", "conversation", "local")),
    "offline": ("sin conexión", ("local",), ("local",)),
    "local_preferred": ("local preferido", ("local", "conversation"), ("local", "reasoning")),
    "max_intelligence": ("máxima inteligencia", ("reasoning", "conversation", "local"), ("reasoning", "conversation", "local")),
    "min_latency": ("mínima latencia", ("conversation", "local"), ("conversation", "local")),
    "min_cost": ("mínimo coste", ("local", "conversation"), ("local", "conversation")),
    "development": ("desarrollo", ("conversation", "local"), ("reasoning", "conversation", "local")),
}

_ANALYSIS = re.compile(
    r"\b(razona|razonalo|piensalo bien|piensa bien|paso a paso|analiza|compara|planifica|disena|estrategia|"
    r"arquitectura|demuestra|deduce|por que|pros y contras|ventajas y desventajas|que es mejor|cual es mejor|"
    r"cual conviene|que me recomiendas)\b"
)
_ENGINEERING = re.compile(
    r"\b(codigo|error|excepcion|bug|fallo|test|tests|funcion|clase|compila|traceback|stack|refactoriza|"
    r"depura|optimiza|consulta sql|algoritmo|api|endpoint|regex)\b"
)
_QUANTITY = re.compile(
    r"\b(a que hora|cuant[oa]s?|que dia|cuanto tiempo|cuanto tarda|cuando termin\w*|en total|"
    r"quien es (?:el|la) (?:mayor|menor|mas \w+|menos \w+))\b"
)
_NUMBER = re.compile(
    r"\d+(?:[:.,]\d+)?|\b(?:una?|dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|quince|veinte|"
    r"treinta|cuarenta|cincuenta|sesenta|cien|media|cuarto|docenas?|mayor|menor)\b"
)
# Figures that make a statement the data of a calculation ("tres reuniones de 45 minutos desde las 9:30"): the
# reasoning tier reads them too, or a faster model's answer can add assumptions the next turn trusts.
_FIGURE = re.compile(
    r"\d+(?:[:.,]\d+)?|\b(?:dos|tres|cuatro|cinco|seis|siete|ocho|nueve|diez|once|doce|quince|veinte|treinta|"
    r"cuarenta|cincuenta|sesenta|cien|docenas?)\b"
)
LONG_REQUEST_WORDS = 45


def assess(text: str, history: Sequence[tuple[str, str]] = (), *, development: bool = False) -> tuple[str, str]:
    """Return (tier, reason): ``reasoning`` when the turn needs more than conversation, else ``conversation``."""
    said = normalize(text)
    if _ANALYSIS.search(said):
        return "reasoning", "análisis o planificación"
    if development and _ENGINEERING.search(said):
        return "reasoning", "pregunta de ingeniería"
    if _QUANTITY.search(said):
        recent = " ".join([said, *(normalize(user) for user, _ in list(history)[-2:])])
        if len(_NUMBER.findall(recent)) >= 2:
            return "reasoning", "cálculo con datos de la conversación"
    if len(_FIGURE.findall(said)) >= 3:
        return "reasoning", "datos para un cálculo"
    if len(said.split()) > LONG_REQUEST_WORDS:
        return "reasoning", "petición larga"
    return "conversation", "conversación"


@dataclass(frozen=True)
class RouteDecision:
    mode: str
    tier: str
    order: tuple[str, ...]  # provider names, in the order they are tried
    reason: str

    def event(self, trace_id: str) -> dict[str, Any]:
        return {"trace_id": trace_id, "mode": self.mode, "tier": self.tier, "order": list(self.order), "reason": self.reason}


class RoutedModel:
    """A ModelProvider that orders the same providers per turn by routing mode and turn complexity."""

    def __init__(
        self,
        providers: Iterable[tuple[str, Any]],  # (role, provider)
        *,
        mode: str = "automatic",
        store: Optional[Path] = None,
        publish: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._by_role: dict[str, list[Any]] = {role: [] for role in ROLES}
        for role, provider in providers:
            if role not in self._by_role:
                raise ValueError(f"unknown provider role {role!r}")
            self._by_role[role].append(provider)
        self._store = store
        self._publish = publish
        self._mode = self._stored_mode() or (mode if mode in MODES else "automatic")
        self._last: Optional[ProviderChain] = None
        self.last_decision: Optional[RouteDecision] = None

    # -- mode ---------------------------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> str:
        """Switch mode for the next turn; returns its Spanish label. Unknown modes raise ValueError."""
        if mode not in MODES:
            raise ValueError(f"unknown routing mode {mode!r}")
        self._mode = mode
        if self._store is not None:
            try:
                self._store.parent.mkdir(parents=True, exist_ok=True)
                self._store.write_text(json.dumps({"mode": mode}), encoding="utf-8")
            except OSError:
                logger.warning("routing mode not persisted", exc_info=True)
        self.publish_state()
        return MODES[mode][0]

    def state(self) -> dict[str, Any]:
        return {
            "mode": self._mode,
            "modes": [{"id": key, "label": label} for key, (label, _, _) in MODES.items()],
            "roles": {role: [getattr(p, "name", "?") for p in items] for role, items in self._by_role.items()},
            "last": {k: v for k, v in self.last_decision.event("").items() if k != "trace_id"} if self.last_decision else None,
        }

    def publish_state(self) -> None:
        if self._publish is not None:
            self._publish("routing.state", **self.state())

    def _stored_mode(self) -> Optional[str]:
        if self._store is None or not self._store.exists():
            return None
        try:
            mode = json.loads(self._store.read_text(encoding="utf-8")).get("mode")
        except (OSError, ValueError, AttributeError):
            return None
        return mode if mode in MODES else None

    # -- routing ------------------------------------------------------------------
    def decide(self, text: str, history: Sequence[tuple[str, str]] = ()) -> RouteDecision:
        label, plain, deep = MODES[self._mode]
        if self._mode in ("automatic", "development", "local_preferred"):
            tier, reason = assess(text, history, development=self._mode == "development")
        else:
            tier, reason = ("reasoning" if plain[0] == "reasoning" else "conversation"), f"modo {label}"
        roles = deep if tier == "reasoning" else plain
        order = tuple(getattr(p, "name", type(p).__name__) for role in roles for p in self._by_role[role])
        served = next((role for role in roles if self._by_role[role]), "none")
        return RouteDecision(self._mode, served, order, reason)

    def for_turn(self, text: str, context: TurnContext) -> ProviderChain:
        """The provider chain for this conversational turn; the decision is published, the words are not."""
        decision = self.decide(text, tuple(getattr(context, "history", ()) or ()))
        self.last_decision = decision
        if self._publish is not None:
            self._publish("model.route", **decision.event(context.trace_id))
        logger.info("model route mode=%s tier=%s order=%s reason=%s", decision.mode, decision.tier, decision.order, decision.reason)
        return self._chain(decision.order)

    def _chain(self, names: Sequence[str]) -> ProviderChain:
        everyone = [p for items in self._by_role.values() for p in items]
        chain = ProviderChain([p for name in names for p in everyone if getattr(p, "name", type(p).__name__) == name])
        self._last = chain
        return chain

    async def generate(self, prompt: str, context: TurnContext) -> AsyncIterator[str]:
        """Non-conversational callers (desktop planner, intent classification): the mode's plain order."""
        roles = MODES[self._mode][1]
        chain = self._chain([getattr(p, "name", type(p).__name__) for role in roles for p in self._by_role[role]])
        async for token in chain.generate(prompt, context):
            yield token

    # -- ProviderChain-compatible provenance (read by the turn manager after a turn) --
    @property
    def providers(self) -> tuple[Any, ...]:
        return tuple(p for items in self._by_role.values() for p in items)

    @property
    def last_provider(self) -> Any:
        return self._last.last_provider if self._last else None

    @property
    def last_selected_provider(self) -> Optional[str]:
        return self._last.last_selected_provider if self._last else None

    @property
    def last_attempts(self) -> list:
        return self._last.last_attempts if self._last else []

    @property
    def last_usage_record(self) -> Any:
        return self._last.last_usage_record if self._last else None
