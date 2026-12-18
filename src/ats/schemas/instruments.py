"""Instrument-level metadata used to translate securities into economic risks."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

SPLIT_TOLERANCE = 1e-6


def normalize_symbol(symbol: str) -> str:
    return symbol.upper().replace(" ", "-").replace(".", "-")


class InstrumentProxy(BaseModel):
    """Stand-in risk readings for a name whose price history is too short (ant-decision-integration D5).

    `beta` is used while no beta is available and the name has fewer than `until_bars` daily closes;
    the name joins the correlation cluster of the first held `cluster_with` symbol while its own
    correlations cannot be computed. Both switch off by themselves once the history is there.
    """

    beta: float = Field(gt=0)
    cluster_with: list[str] = Field(min_length=1)
    until_bars: int = Field(60, ge=21)
    note: str = ""


class InstrumentRiskMeta(BaseModel):
    economic_entity: str = ""
    label: str = ""
    risk_symbol: str = ""
    layer_symbol: str = ""
    # Explicit chain-layer key for RISK attribution. Wins over `layer_symbol` lookup when a
    # holding is not (or not only) a roster ticker of a layer — ETFs, names the roster
    # lists twice, or names held for a layer they are not analysed in.
    layer_key: str = ""
    # Proportional attribution across several layers (l1-model-layer-coverage D3), e.g. GOOG
    # {L1_app: 0.3, L2_cloud: 0.5, L5_chip_design: 0.2}. Exclusive with `layer_key`; fractions sum to 1.
    # Only layer exposure and an order's layer increment are split: single-name cap, beta, clusters and
    # stress stay whole-symbol (they are price risks, not business lines).
    layer_split: dict[str, float] = Field(default_factory=dict)
    exposure_multiplier: float = Field(1.0, gt=0)
    product_type: str = "stock"
    proxy: InstrumentProxy | None = None

    @model_validator(mode="after")
    def _split_is_a_partition(self):
        if not self.layer_split:
            return self
        if self.layer_key:
            raise ValueError("layer_split and layer_key are exclusive")
        if any(value <= 0 for value in self.layer_split.values()):
            raise ValueError("layer_split fractions must be positive")
        if abs(sum(self.layer_split.values()) - 1.0) > SPLIT_TOLERANCE:
            raise ValueError(f"layer_split fractions must sum to 1, got {sum(self.layer_split.values()):.6f}")
        return self


class ResolvedInstrumentRisk(BaseModel):
    symbol: str
    economic_entity: str
    label: str
    risk_symbol: str
    layer_symbol: str
    layer_key: str = ""
    layer_split: dict[str, float] = Field(default_factory=dict)
    exposure_multiplier: float = 1.0
    product_type: str = "stock"
    proxy: InstrumentProxy | None = None

    def layers(self, layer_of) -> list[tuple[str, float]]:
        """(layer key, fraction) pairs this instrument's exposure is attributed to; `layer_of` maps a roster
        ticker to its layer for instruments with neither an explicit key nor a split."""
        if self.layer_split:
            return list(self.layer_split.items())
        key = self.layer_key or layer_of(self.layer_symbol)
        return [(key, 1.0)] if key else []


class InstrumentRiskRegistry(BaseModel):
    instruments: dict[str, InstrumentRiskMeta] = Field(default_factory=dict)

    def resolve(self, symbol: str) -> ResolvedInstrumentRisk:
        upper = symbol.upper()
        norm = normalize_symbol(symbol)
        meta = self.instruments.get(upper) or self.instruments.get(symbol)
        if meta is None:
            meta = next(
                (value for key, value in self.instruments.items()
                 if normalize_symbol(key) == norm),
                InstrumentRiskMeta(),
            )
        entity = meta.economic_entity or norm
        risk_symbol = meta.risk_symbol or symbol
        return ResolvedInstrumentRisk(
            symbol=symbol,
            economic_entity=entity,
            label=meta.label or risk_symbol,
            risk_symbol=risk_symbol,
            layer_symbol=meta.layer_symbol or risk_symbol,
            layer_key=meta.layer_key,
            layer_split=dict(meta.layer_split),
            exposure_multiplier=meta.exposure_multiplier,
            product_type=meta.product_type,
            proxy=meta.proxy,
        )
