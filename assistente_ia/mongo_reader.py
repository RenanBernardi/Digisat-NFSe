from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from pymongo import MongoClient
from pymongo.errors import PyMongoError

from .config import MONGODB_URI, MONGODB_DATABASE, MONGODB_COLLECTION

TIPOS = {
    "CF-e": "CF-e",
    "NFC-e": "NotaFiscalConsumidorEletronica",
    "NF-e Saída": "NotaFiscalEletronicaSaida",
    "NF-e Entrada": "NotaFiscalEletronicaEntrada",
}
MAX_DIAS = 90
MAX_DOCUMENTOS_ANALISADOS = 5000
MAX_AMOSTRAS = 10

PROJECAO = {
    "_id": 0,
    "Numero": 1,
    "DataHoraEmissao": 1,
    "Situacao.Descricao": 1,
    "_t": 1,
}


def _parse_data(valor: str, campo: str) -> datetime:
    try:
        return datetime.strptime(valor, "%Y-%m-%d")
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{campo} deve estar no formato AAAA-MM-DD.") from exc


def _tipo_corresponde(documento: dict[str, Any], tipo: str) -> bool:
    if tipo == "CF-e":
        return True
    marcador = documento.get("_t", {})
    discriminador = TIPOS[tipo]
    if isinstance(marcador, dict):
        return discriminador in marcador
    if isinstance(marcador, (list, tuple)):
        return discriminador in marcador
    if isinstance(marcador, str):
        return discriminador in marcador
    return False


def consultar_movimentacoes(
    data_inicio: str,
    data_fim: str,
    tipo: str,
    limite_amostras: int = 5,
) -> dict[str, Any]:
    """Consulta somente metadados; não recupera XML nem dados fiscais pessoais."""
    if not MONGODB_URI:
        return {"ok": False, "erro": "MONGODB_URI não configurada no arquivo .env local."}
    if tipo not in TIPOS:
        return {"ok": False, "erro": "Tipo inválido. Use CF-e, NFC-e, NF-e Saída ou NF-e Entrada."}

    try:
        inicio = _parse_data(data_inicio, "data_inicio")
        fim = _parse_data(data_fim, "data_fim")
    except ValueError as exc:
        return {"ok": False, "erro": str(exc)}
    if fim < inicio:
        return {"ok": False, "erro": "A data_fim não pode ser anterior à data_inicio."}
    if (fim - inicio).days + 1 > MAX_DIAS:
        return {"ok": False, "erro": f"O período máximo permitido é de {MAX_DIAS} dias."}

    try:
        limite_amostras = max(0, min(int(limite_amostras), MAX_AMOSTRAS))
    except (TypeError, ValueError):
        limite_amostras = 5

    filtro: dict[str, Any] = {
        "DataHoraEmissao": {"$gte": inicio, "$lt": fim + timedelta(days=1)}
    }
    if tipo == "CF-e":
        filtro["XmlTexto"] = {"$nin": [None, ""]}
    else:
        # $elemMatch: basta UM histórico com XML. O antigo {"Historicos.Xml": {"$ne": ""}}
        # descartava o documento inteiro se qualquer histórico tivesse XML vazio.
        filtro["Historicos"] = {"$elemMatch": {"Xml": {"$nin": [None, ""]}}}

    cliente = None
    try:
        cliente = MongoClient(
            MONGODB_URI,
            serverSelectionTimeoutMS=5000,
            connectTimeoutMS=5000,
        )
        colecao = cliente[MONGODB_DATABASE][MONGODB_COLLECTION]
        cursor = colecao.find(filtro, PROJECAO).limit(MAX_DOCUMENTOS_ANALISADOS + 1)

        total = 0
        por_situacao: dict[str, int] = {}
        amostras: list[dict[str, str]] = []
        analisados = 0
        truncado = False

        for doc in cursor:
            analisados += 1
            if analisados > MAX_DOCUMENTOS_ANALISADOS:
                truncado = True
                break
            if not _tipo_corresponde(doc, tipo):
                continue

            total += 1
            situacao = doc.get("Situacao") or {}
            descricao = str(situacao.get("Descricao") or "Não informada") if isinstance(situacao, dict) else "Não informada"
            por_situacao[descricao] = por_situacao.get(descricao, 0) + 1
            if len(amostras) < limite_amostras:
                data = doc.get("DataHoraEmissao")
                amostras.append({
                    "numero": str(doc.get("Numero", "Não informado")),
                    "data_emissao": data.isoformat(sep=" ") if isinstance(data, datetime) else str(data or "Não informada"),
                    "situacao": descricao,
                })

        return {
            "ok": True,
            "origem": f"{MONGODB_DATABASE}.{MONGODB_COLLECTION}",
            "tipo": tipo,
            "data_inicio": data_inicio,
            "data_fim": data_fim,
            "total_encontrado": total,
            "documentos_analisados": min(analisados, MAX_DOCUMENTOS_ANALISADOS),
            "resultado_truncado": truncado,
            "total_por_situacao": dict(sorted(por_situacao.items(), key=lambda kv: -kv[1])),
            "amostras": amostras,
            "observacao": (
                "Somente metadados foram retornados. XML e identificadores fiscais não são enviados à IA."
                + (" Limite de segurança atingido; o resultado pode ser parcial." if truncado else "")
            ),
        }
    except (PyMongoError, OSError) as exc:
        return {"ok": False, "erro": f"Falha no MongoDB ({type(exc).__name__}): {exc}"}
    finally:
        if cliente is not None:
            cliente.close()
