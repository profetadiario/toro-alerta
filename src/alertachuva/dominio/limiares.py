"""Limiares das regras de risco.

Valores padrão derivados de 9 temporais com alagamento noticiado em Juiz de
Fora (2022–2026), cruzados com a estação A518 do INMET (2007–2026):
- todos tiveram >= ~23 mm em 1 h e >= 35 mm em 3 h;
- 09/02/2026 alagou com 36 mm/h após 131 mm em 3 dias (solo encharcado);
- o Paraibuna transbordou quando a semana passou de ~190 mm.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from .modelos import ErroDominio


@dataclass(frozen=True, slots=True)
class Limiares:
    chuva_1h_alerta_mm: float = 15
    chuva_1h_perigo_mm: float = 25
    chuva_3h_perigo_mm: float = 35
    solo_encharcado_72h_mm: float = 70
    chuva_1h_perigo_solo_encharcado_mm: float = 15
    rio_7d_atencao_mm: float = 100
    rio_7d_alerta_mm: float = 150
    rio_7d_perigo_mm: float = 190
    radar_dbz_forte: int = 45
    radar_dbz_moderada: int = 35
    radar_raio_local_km: float = 5
    radar_raio_aproximacao_km: float = 25
    pluviometro_raio_km: float = 4
    pontos_alagamento_raio_km: float = 1.0
    rio_distancia_max_km: float = 0.5
    dados_velhos_min: int = 90
    repetir_alerta_apos_h: float = 3

    def __post_init__(self) -> None:
        for f in fields(self):
            if getattr(self, f.name) < 0:
                raise ErroDominio(f"limiar negativo: {f.name}")
        if not self.chuva_1h_alerta_mm <= self.chuva_1h_perigo_mm:
            raise ErroDominio("chuva_1h_alerta_mm deve ser <= chuva_1h_perigo_mm")
        if not self.rio_7d_atencao_mm <= self.rio_7d_alerta_mm <= self.rio_7d_perigo_mm:
            raise ErroDominio("limiares do rio fora de ordem (atenção <= alerta <= perigo)")
        if not self.radar_dbz_moderada <= self.radar_dbz_forte:
            raise ErroDominio("radar_dbz_moderada deve ser <= radar_dbz_forte")
        if not self.radar_raio_local_km <= self.radar_raio_aproximacao_km:
            raise ErroDominio("raio local do radar deve ser <= raio de aproximação")

    @classmethod
    def de_dict(cls, dados: dict[str, object]) -> Limiares:
        conhecidos = {f.name for f in fields(cls)}
        desconhecidos = {k for k in dados if not k.startswith("_")} - conhecidos
        if desconhecidos:
            raise ErroDominio(f"limiares desconhecidos: {sorted(desconhecidos)}")
        return cls(**{k: v for k, v in dados.items() if k in conhecidos})  # type: ignore[arg-type]

    def como_dict(self) -> dict[str, float]:
        return asdict(self)
