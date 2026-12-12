"""Limiares das regras de risco.

Valores padrão derivados de 9 temporais com alagamento noticiado em Juiz de
Fora (2022–2026), cruzados com a estação A518 do INMET (2007–2026), e de 5
temporais de nov/2026 (pluviômetro do bairro, pela imprensa):
- todos tiveram >= 23 mm em 1 h E >= 30 mm em 3 h (PERIGO exige os dois);
- 09/02/2026 alagou com 36 mm/h após 131 mm em 3 dias (solo encharcado);
- o Paraibuna transbordou quando a semana passou de ~190 mm.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

from .modelos import ErroDominio


@dataclass(frozen=True, slots=True)
class Limiares:
    chuva_1h_alerta_mm: float = 15
    # PERIGO de alagamento só quando a chuva medida passa das DUAS marcas: 1 h e 3 h.
    # Pancada curta (só 1 h) ou chuva longa e fraca (só 3 h) ficam em ALERTA.
    chuva_1h_perigo_mm: float = 23
    chuva_3h_perigo_mm: float = 30
    solo_encharcado_72h_mm: float = 70
    chuva_1h_perigo_solo_encharcado_mm: float = 15
    chuva_3h_perigo_solo_encharcado_mm: float = 25
    rio_7d_atencao_mm: float = 100
    rio_7d_alerta_mm: float = 150
    rio_7d_perigo_mm: float = 190
    radar_dbz_forte: int = 45
    radar_dbz_moderada: int = 35
    radar_raio_local_km: float = 5
    # radar forte perto, mas o pluviômetro mais próximo com menos que isto na última
    # hora: ainda não chove forte no chão (só ATENÇÃO)
    radar_chuva_confirma_mm: float = 2
    radar_raio_aproximacao_km: float = 10
    pluviometro_raio_km: float = 4
    pontos_alagamento_raio_km: float = 1.0
    # só cita um ponto que já alagou quando a chuva da última hora passa desta
    # fração do limite dele (menor chuva com que já alagou)
    pontos_alagamento_fracao: float = 0.7
    rio_distancia_max_km: float = 0.5
    dados_velhos_min: int = 90
    repetir_alerta_apos_h: float = 3
    # Deslizamento: só para locais dentro de área de risco geológico mapeada
    # pela Defesa Civil com grau >= deslizamento_grau_minimo (3 = R3 alto).
    # Valores iniciais, no padrão de chuva acumulada de planos de contingência
    # (72 h e 24 h); calibrar com as ocorrências de JF.
    deslizamento_grau_minimo: int = 3
    deslizamento_72h_atencao_mm: float = 50
    deslizamento_72h_alerta_mm: float = 80
    deslizamento_72h_perigo_mm: float = 120
    deslizamento_24h_alerta_mm: float = 60
    deslizamento_24h_perigo_mm: float = 90
    # PERIGO de deslizamento: encosta já encharcada (72 h/24 h de alerta) E chuva
    # forte agora em 1 h e 3 h. Com acumulado extremo (72 h/24 h de perigo) basta
    # ainda estar chovendo (marcas "_extremo"). Sem chuva agora, fica em ALERTA.
    deslizamento_1h_perigo_mm: float = 15
    deslizamento_3h_perigo_mm: float = 25
    deslizamento_1h_perigo_extremo_mm: float = 5
    deslizamento_3h_perigo_extremo_mm: float = 10
    # Queda de blocos (encosta de rocha fraturada, ex.: pedreira do Morro do Cristo):
    # pedra cai com pouca chuva, então os limites são bem mais baixos e olham também
    # a chuva de 1 h. Atenção -> ATENÇÃO; dormir fora -> ALERTA; sair até a vistoria
    # -> PERIGO. Só chuva medida (nada de previsão). Vale até a margem da área.
    queda_blocos_72h_atencao_mm: float = 30
    queda_blocos_1h_atencao_mm: float = 10
    queda_blocos_72h_dormir_fora_mm: float = 60
    queda_blocos_24h_dormir_fora_mm: float = 40
    queda_blocos_1h_dormir_fora_mm: float = 20
    queda_blocos_72h_vistoria_mm: float = 120
    queda_blocos_margem_m: float = 100

    def __post_init__(self) -> None:
        for f in fields(self):
            if getattr(self, f.name) < 0:
                raise ErroDominio(f"limiar negativo: {f.name}")
        if not self.chuva_1h_alerta_mm <= self.chuva_1h_perigo_mm:
            raise ErroDominio("chuva_1h_alerta_mm deve ser <= chuva_1h_perigo_mm")
        if not self.chuva_1h_perigo_mm <= self.chuva_3h_perigo_mm:
            raise ErroDominio("chuva_1h_perigo_mm deve ser <= chuva_3h_perigo_mm (3 h inclui a última hora)")
        if not self.chuva_1h_perigo_solo_encharcado_mm <= self.chuva_3h_perigo_solo_encharcado_mm:
            raise ErroDominio("limiares de solo encharcado fora de ordem (1 h <= 3 h)")
        if not self.rio_7d_atencao_mm <= self.rio_7d_alerta_mm <= self.rio_7d_perigo_mm:
            raise ErroDominio("limiares do rio fora de ordem (atenção <= alerta <= perigo)")
        if not self.radar_dbz_moderada <= self.radar_dbz_forte:
            raise ErroDominio("radar_dbz_moderada deve ser <= radar_dbz_forte")
        if not 1 <= self.deslizamento_grau_minimo <= 4:
            raise ErroDominio("deslizamento_grau_minimo deve ser de 1 (R1) a 4 (R4)")
        if not self.deslizamento_72h_atencao_mm <= self.deslizamento_72h_alerta_mm <= self.deslizamento_72h_perigo_mm:
            raise ErroDominio("limiares de deslizamento em 72 h fora de ordem (atenção <= alerta <= perigo)")
        if not self.deslizamento_24h_alerta_mm <= self.deslizamento_24h_perigo_mm:
            raise ErroDominio("limiares de deslizamento em 24 h fora de ordem (alerta <= perigo)")
        if not self.queda_blocos_72h_atencao_mm <= self.queda_blocos_72h_dormir_fora_mm <= self.queda_blocos_72h_vistoria_mm:
            raise ErroDominio("limiares de queda de blocos em 72 h fora de ordem (atenção <= dormir fora <= vistoria)")
        if not self.queda_blocos_1h_atencao_mm <= self.queda_blocos_1h_dormir_fora_mm:
            raise ErroDominio("limiares de queda de blocos em 1 h fora de ordem (atenção <= dormir fora)")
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
