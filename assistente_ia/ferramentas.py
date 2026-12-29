"""Ferramentas (somente leitura) que o Claude pode chamar, com validação das entradas."""
from __future__ import annotations

import json
from typing import Any, Callable

from .digisatweb import (
    TIPOS_DFE,
    diagnostico_gerenciador_digisatweb,
    resumo_dfe_digisatweb,
    status_servidor_digisatweb,
)
from .mongo_reader import TIPOS as TIPOS_MONGO, consultar_movimentacoes

# eager_input_streaming: as entradas chegam em streaming; por isso cada entrada é validada
# aqui antes de executar (o servidor não valida nesse modo).
TOOLS: list[dict[str, Any]] = [
    {
        "name": "consultar_movimentacoes",
        "description": (
            "Conta e amostra movimentações fiscais (CF-e, NFC-e, NF-e) no MongoDB local do SuiteG6. "
            "Retorna total, total por situação e até 10 amostras (número, data, situação). "
            "Período máximo de 90 dias por chamada. Não retorna XML, CPF nem CNPJ."
        ),
        "eager_input_streaming": True,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "data_inicio": {"type": "string", "description": "Data inicial inclusiva, AAAA-MM-DD."},
                "data_fim": {"type": "string", "description": "Data final inclusiva, AAAA-MM-DD."},
                "tipo": {"type": "string", "enum": list(TIPOS_MONGO)},
                "limite_amostras": {"type": "integer", "description": "Quantidade de amostras, de 0 a 10."},
            },
            "required": ["data_inicio", "data_fim", "tipo", "limite_amostras"],
            "additionalProperties": False,
        },
    },
    {
        "name": "status_servidor_digisatweb",
        "description": (
            "Verifica se o servidor DigisatWeb está online: status HTTP, latência, versão da aplicação e "
            "se a tela de login carrega. Não faz login nem envia credenciais."
        ),
        "eager_input_streaming": True,
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "diagnostico_gerenciador_digisatweb",
        "description": (
            "Diagnóstico local do Gerenciador DigisatWeb e do DigisatWeb Desktop nesta máquina: se estão "
            "instalados e rodando, configuração de impressora/balança/SAT (sem dados sensíveis), verificações "
            "de vínculo/token/certificado e os erros mais frequentes dos logs no período."
        ),
        "eager_input_streaming": True,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "dias": {"type": "integer", "description": "Quantos dias de log analisar, de 1 a 30."},
            },
            "required": ["dias"],
            "additionalProperties": False,
        },
    },
    {
        "name": "resumo_dfe_digisatweb",
        "description": (
            "Resume os XMLs fiscais que o DigisatWeb Desktop guardou localmente: quantidade e valor por "
            "emitente (4 últimos dígitos do CNPJ), tipo, mês e situação (Concluido, Rejeitado, Aguardando, "
            "Cancelado). Use string vazia em mes_inicio/mes_fim para não filtrar."
        ),
        "eager_input_streaming": True,
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "mes_inicio": {"type": "string", "description": "Mês inicial AAAA-MM, ou vazio."},
                "mes_fim": {"type": "string", "description": "Mês final AAAA-MM, ou vazio."},
                "tipo": {"type": "string", "enum": TIPOS_DFE},
            },
            "required": ["mes_inicio", "mes_fim", "tipo"],
            "additionalProperties": False,
        },
    },
]

# Rótulo amigável exibido no chat enquanto a ferramenta roda.
ROTULOS = {
    "consultar_movimentacoes": "Consultando movimentações no MongoDB",
    "status_servidor_digisatweb": "Verificando o servidor DigisatWeb",
    "diagnostico_gerenciador_digisatweb": "Analisando Gerenciador e Desktop DigisatWeb",
    "resumo_dfe_digisatweb": "Lendo XMLs locais do DigisatWeb Desktop",
}

_TIPOS_PY = {"string": str, "integer": int}
_SCHEMAS = {tool["name"]: tool["input_schema"] for tool in TOOLS}
_FUNCOES: dict[str, Callable[..., dict[str, Any]]] = {
    "consultar_movimentacoes": consultar_movimentacoes,
    "status_servidor_digisatweb": status_servidor_digisatweb,
    "diagnostico_gerenciador_digisatweb": diagnostico_gerenciador_digisatweb,
    "resumo_dfe_digisatweb": resumo_dfe_digisatweb,
}


def validar_entrada(nome: str, entrada: Any) -> str | None:
    """Retorna None se a entrada respeita o schema da ferramenta, ou a descrição do problema."""
    schema = _SCHEMAS.get(nome)
    if schema is None:
        return f"Ferramenta desconhecida: {nome}"
    if not isinstance(entrada, dict):
        return "A entrada deve ser um objeto JSON."
    propriedades = schema["properties"]
    extras = set(entrada) - set(propriedades)
    if extras:
        return f"Campos não permitidos: {', '.join(sorted(extras))}"
    for campo in schema["required"]:
        if campo not in entrada:
            return f"Campo obrigatório ausente: {campo}"
    for campo, valor in entrada.items():
        regra = propriedades[campo]
        tipo_py = _TIPOS_PY[regra["type"]]
        if not isinstance(valor, tipo_py) or isinstance(valor, bool):
            return f"Campo {campo} deve ser do tipo {regra['type']}."
        if "enum" in regra and valor not in regra["enum"]:
            return f"Campo {campo} deve ser um de: {', '.join(regra['enum'])}."
    return None


def executar_ferramenta(nome: str, entrada: Any) -> tuple[str, bool]:
    """Executa a ferramenta. Retorna (conteúdo JSON para o tool_result, is_error)."""
    problema = validar_entrada(nome, entrada)
    if problema:
        return json.dumps({"INVALID_JSON": json.dumps(entrada, ensure_ascii=False, default=str),
                           "erro": problema}, ensure_ascii=False), True
    argumentos = {k: (v or None) if k in ("mes_inicio", "mes_fim") else v for k, v in entrada.items()}
    try:
        resultado = _FUNCOES[nome](**argumentos)
    except Exception as exc:  # noqa: BLE001 - devolvido ao modelo como erro da ferramenta
        return json.dumps({"ok": False, "erro": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False), True
    return json.dumps(resultado, ensure_ascii=False, default=str), not resultado.get("ok", True)
