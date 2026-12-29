"""Integração somente leitura com o DigisatWeb.

O DigisatWeb não expõe uma API pública de consulta (as rotas /api/v1/*_manager são de uso
exclusivo do Gerenciador e exigem o token protegido dele, e o banco local do Desktop é
criptografado). Por isso o OneClick usa apenas fontes seguras e sem credenciais:

1. Status do servidor DigisatWeb (HTTP GET na página inicial, sem login).
2. Diagnóstico do Gerenciador DigisatWeb e do DigisatWeb Desktop instalados na máquina
   (processos, configuração sem dados sensíveis e erros recentes dos logs).
3. Resumo dos XMLs fiscais que o DigisatWeb Desktop guarda localmente em DFe\\.

Nada é escrito, enviado ou alterado. CNPJ, CPF, chaves de acesso, IDs e tokens são
mascarados antes de qualquer dado sair destas funções.
"""
from __future__ import annotations

import re
import subprocess
import time
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import requests
import urllib3

from .config import (
    DIGISATWEB_DESKTOP_DIR,
    DIGISATWEB_GERENCIADOR_DIR,
    DIGISATWEB_URL,
    DIGISATWEB_VERIFICAR_SSL,
)

TIPOS_DFE = ["Todos", "NFC-e", "NF-e Saída", "NF-e Entrada", "CF-e"]
MAX_DIAS_LOG = 30
MAX_GRUPOS_ERRO = 15

# Campos do config.xml do Gerenciador que podem ser exibidos (o restante é sensível ou irrelevante).
CAMPOS_CONFIG_SEGUROS = [
    "SiglaUf", "IniciarApplicationStartup", "IniciarManagerStartup", "ImpressoraSelecionada",
    "LarguraPaginaImpressora", "MarcaBalanca", "ModeloBalanca", "PortaBalanca",
    "BitsPorSegundoBalanca", "TempoLimiteBalanca", "MarcaSat", "TipoCertificadoSat",
]


# ---------------------------------------------------------------------------
# Mascaramento
# ---------------------------------------------------------------------------

_MASCARAS = [
    (re.compile(r"\b\d{44}\b"), "<chave-acesso>"),
    (re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b"), "<cnpj>"),
    (re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"), "<cpf>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<id>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<email>"),
    (re.compile(r"(?i)(bearer|token|senha|password|chave_mestra)[=:\s]+\S+"), r"\1=<oculto>"),
    (re.compile(r"(?i)[a-z]:\\users\\[^\\\s]+"), r"C:\\Users\\<usuario>"),
]


def mascarar(texto: str) -> str:
    for padrao, substituto in _MASCARAS:
        texto = padrao.sub(substituto, texto)
    return texto


def _apelido_emitente(pasta_cnpj: str) -> str:
    digitos = re.sub(r"\D", "", pasta_cnpj)
    return f"Emitente final {digitos[-4:]}" if len(digitos) >= 4 else "Emitente"


# ---------------------------------------------------------------------------
# 1. Status do servidor
# ---------------------------------------------------------------------------

def status_servidor_digisatweb() -> dict[str, Any]:
    """Verifica se o servidor DigisatWeb responde. Não envia credenciais."""
    url = DIGISATWEB_URL.rstrip("/") + "/"
    if not DIGISATWEB_VERIFICAR_SSL:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    inicio = time.perf_counter()
    try:
        resposta = requests.get(url, timeout=8, verify=DIGISATWEB_VERIFICAR_SSL,
                                headers={"User-Agent": "OneClick-Suporte"})
    except requests.exceptions.SSLError as exc:
        return {"ok": False, "url": url, "situacao": "Erro de certificado SSL",
                "detalhe": mascarar(str(exc))[:300],
                "dica": "Servidor interno com certificado próprio: use DIGISATWEB_VERIFICAR_SSL=false no .env."}
    except requests.exceptions.Timeout:
        return {"ok": False, "url": url, "situacao": "Sem resposta (tempo esgotado em 8 s)"}
    except requests.exceptions.ConnectionError as exc:
        return {"ok": False, "url": url, "situacao": "Servidor inacessível",
                "detalhe": mascarar(str(exc))[:300],
                "dica": "Verifique rede/VPN, se o IP do servidor mudou e se o serviço está ligado."}

    latencia_ms = round((time.perf_counter() - inicio) * 1000)
    html = resposta.text or ""
    titulo = re.search(r"<title>\s*([^<]+?)\s*</title>", html, re.I)
    versao = re.search(r"\?v=([\w.\-]+)", html)
    pagina_login = "chave_mestra" in html or "/login" in resposta.url

    if resposta.status_code == 200 and titulo and "digisat" in titulo.group(1).lower():
        situacao = "Online"
    elif resposta.status_code in (502, 503, 504):
        situacao = (f"Servidor web ativo, mas a aplicação DigisatWeb não responde "
                    f"(HTTP {resposta.status_code} - {resposta.reason})")
    else:
        situacao = f"Resposta inesperada (HTTP {resposta.status_code})"

    return {
        "ok": situacao == "Online",
        "url": url,
        "situacao": situacao,
        "http_status": resposta.status_code,
        "latencia_ms": latencia_ms,
        "servidor_web": resposta.headers.get("Server", "não informado"),
        "titulo_pagina": titulo.group(1) if titulo else None,
        "versao_aplicacao": versao.group(1) if versao else None,
        "tela_de_login_disponivel": pagina_login,
        "verificado_em": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


# ---------------------------------------------------------------------------
# 2. Diagnóstico do Gerenciador / Desktop
# ---------------------------------------------------------------------------

def _processo_em_execucao(nome_exe: str) -> bool | None:
    try:
        saida = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {nome_exe}", "/NH"],
                               capture_output=True, text=True, encoding="cp850", errors="replace",
                               timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return nome_exe.lower() in saida.lower()
    except Exception:
        return None


def _ler_config_gerenciador(pasta: Path) -> dict[str, Any]:
    arquivo = pasta / "Dados" / "config.xml"
    if not arquivo.exists():
        return {"encontrado": False}
    try:
        raiz = ET.parse(arquivo).getroot()
    except ET.ParseError as exc:
        return {"encontrado": True, "erro": f"config.xml inválido: {exc}"}

    def valor(tag: str) -> str:
        elemento = raiz.find(tag)
        return (elemento.text or "").strip() if elemento is not None else ""

    config: dict[str, Any] = {"encontrado": True}
    for campo in CAMPOS_CONFIG_SEGUROS:
        if valor(campo):
            config[campo] = valor(campo)

    assinatura = valor("AssinaturaSat")
    if not assinatura:
        estado_assinatura = "não configurada"
    elif assinatura.lower().startswith("erro"):
        estado_assinatura = f"INVÁLIDA - o campo contém uma mensagem de erro: {mascarar(assinatura)[:120]}"
    else:
        estado_assinatura = "configurada"

    config["verificacoes"] = {
        "empresa_vinculada": bool(valor("EmpresaId")),
        "usuario_vinculado": bool(valor("UsuarioId")),
        "token_configurado": bool(valor("TokenProtegido")),
        "certificado_configurado": bool(valor("ThumbPrintCertificado")),
        "assinatura_sat": estado_assinatura,
        "codigo_ativacao_sat_configurado": bool(valor("CodigoAtivacaoSatProtegido")),
    }
    return config


_SEPARADOR_LOG = re.compile(r"\|\s*Time\s+\d{1,2}:\d{2}:\d{2}(?:\.\d+)?")


def _resumir_logs_gerenciador(pasta: Path, dias: int) -> dict[str, Any]:
    pasta_logs = pasta / "Logs"
    if not pasta_logs.exists():
        return {"encontrado": False}
    limite = date.today() - timedelta(days=dias - 1)
    grupos: dict[tuple[str, str], dict[str, Any]] = {}
    por_dia: Counter[str] = Counter()

    for pasta_dia in sorted(pasta_logs.iterdir()):
        try:
            dia = datetime.strptime(pasta_dia.name, "%Y-%m-%d").date()
        except ValueError:
            continue
        if dia < limite:
            continue
        for arquivo in pasta_dia.glob("*.txt"):
            texto = arquivo.read_text(encoding="utf-8", errors="replace")
            for bloco in _SEPARADOR_LOG.split(texto):
                linhas = [linha.strip() for linha in bloco.strip().splitlines() if linha.strip()]
                if not linhas:
                    continue
                # Primeira linha útil = mensagem; ignora HTML de páginas de erro e stack traces.
                mensagem = linhas[0]
                if mensagem.startswith("HTTP") and len(linhas) > 1:
                    titulo = re.search(r"<title>([^<]+)</title>", bloco)
                    mensagem = f"{mensagem.split(':')[0]} {titulo.group(1) if titulo else ''}".strip()
                mensagem = re.sub(r"\s+", " ", mascarar(mensagem))[:200]
                chave = (arquivo.stem, mensagem)
                grupo = grupos.setdefault(chave, {"rotina": arquivo.stem, "mensagem": mensagem,
                                                  "ocorrencias": 0, "ultima_data": None})
                grupo["ocorrencias"] += 1
                grupo["ultima_data"] = max(filter(None, [grupo["ultima_data"], dia.isoformat()]))
                por_dia[dia.isoformat()] += 1

    principais = sorted(grupos.values(), key=lambda g: (-g["ocorrencias"], g["rotina"]))
    return {
        "encontrado": True,
        "periodo_dias": dias,
        "total_registros": sum(por_dia.values()),
        "registros_por_dia": dict(sorted(por_dia.items())),
        "principais_erros": principais[:MAX_GRUPOS_ERRO],
    }


def _resumir_logs_desktop(pasta: Path, dias: int) -> dict[str, Any]:
    pasta_logs = pasta / "Logs"
    if not pasta_logs.exists():
        return {"encontrado": False}
    limite = datetime.now() - timedelta(days=dias)
    grupos: dict[tuple[str, str], dict[str, Any]] = {}
    ultima_ocorrencia = None

    for arquivo in pasta_logs.glob("*.log"):
        texto = arquivo.read_text(encoding="utf-8", errors="replace")
        for bloco in texto.split("-" * 50):
            data_hora = re.search(r"Data/Hora:\s*([\d\- :]+)", bloco)
            mensagem = re.search(r"Mensagem:\s*(.+)", bloco)
            if not (data_hora and mensagem):
                continue
            try:
                momento = datetime.strptime(data_hora.group(1).strip(), "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            ultima_ocorrencia = max(filter(None, [ultima_ocorrencia, momento]))
            if momento < limite:
                continue
            rotina = re.search(r"Descriminador:\s*(\S+)", bloco)
            texto_msg = mascarar(mensagem.group(1).strip())
            texto_msg = re.sub(r"N[ºo°]:?\s*\d+", "Nº <n>", texto_msg)[:200]
            chave = (rotina.group(1) if rotina else "?", texto_msg)
            grupo = grupos.setdefault(chave, {"rotina": chave[0], "mensagem": texto_msg, "ocorrencias": 0})
            grupo["ocorrencias"] += 1

    return {
        "encontrado": True,
        "periodo_dias": dias,
        "ultimo_erro_registrado": ultima_ocorrencia.strftime("%Y-%m-%d %H:%M") if ultima_ocorrencia else None,
        "principais_erros": sorted(grupos.values(), key=lambda g: -g["ocorrencias"])[:MAX_GRUPOS_ERRO],
    }


def diagnostico_gerenciador_digisatweb(dias: int = 7) -> dict[str, Any]:
    """Diagnóstico local do Gerenciador DigisatWeb e do DigisatWeb Desktop (somente leitura)."""
    try:
        dias = max(1, min(int(dias), MAX_DIAS_LOG))
    except (TypeError, ValueError):
        dias = 7
    gerenciador = Path(DIGISATWEB_GERENCIADOR_DIR)
    desktop = Path(DIGISATWEB_DESKTOP_DIR)

    return {
        "ok": True,
        "gerenciador": {
            "instalado": gerenciador.exists(),
            "em_execucao": _processo_em_execucao("GerenciadorDigisatWeb.exe"),
            "configuracao": _ler_config_gerenciador(gerenciador) if gerenciador.exists() else None,
            "logs": _resumir_logs_gerenciador(gerenciador, dias) if gerenciador.exists() else None,
        },
        "desktop": {
            "instalado": desktop.exists(),
            "em_execucao": _processo_em_execucao("DigisatWeb Desktop.exe"),
            "logs": _resumir_logs_desktop(desktop, dias) if desktop.exists() else None,
        },
        "observacao": "Dados sensíveis (CNPJ, IDs, tokens, certificado) foram omitidos ou mascarados.",
    }


# ---------------------------------------------------------------------------
# 3. Resumo dos XMLs locais do DigisatWeb Desktop
# ---------------------------------------------------------------------------

_VNF = re.compile(r"<vNF>([\d.]+)</vNF>")
_VCFE = re.compile(r"<vCFe>([\d.]+)</vCFe>")


def _parse_mes(valor: str | None, campo: str) -> str | None:
    if not valor:
        return None
    try:
        return datetime.strptime(valor.strip(), "%Y-%m").strftime("%Y-%m")
    except ValueError as exc:
        raise ValueError(f"{campo} deve estar no formato AAAA-MM.") from exc


def resumo_dfe_digisatweb(mes_inicio: str | None = None, mes_fim: str | None = None,
                          tipo: str = "Todos") -> dict[str, Any]:
    """Conta os XMLs locais do DigisatWeb Desktop por emitente, tipo, mês e situação."""
    pasta = Path(DIGISATWEB_DESKTOP_DIR) / "DFe"
    if not pasta.exists():
        return {"ok": False, "erro": f"Pasta de XMLs do DigisatWeb Desktop não encontrada: {pasta}"}
    if tipo not in TIPOS_DFE:
        return {"ok": False, "erro": f"Tipo inválido. Use: {', '.join(TIPOS_DFE)}."}
    try:
        inicio = _parse_mes(mes_inicio, "mes_inicio")
        fim = _parse_mes(mes_fim, "mes_fim")
    except ValueError as exc:
        return {"ok": False, "erro": str(exc)}
    if inicio and fim and fim < inicio:
        return {"ok": False, "erro": "mes_fim não pode ser anterior a mes_inicio."}

    linhas: dict[tuple[str, str, str, str], dict[str, Any]] = defaultdict(lambda: {"documentos": 0, "valor_total": 0.0})
    por_situacao: Counter[str] = Counter()
    eventos = 0

    # Estrutura: DFe\<CNPJ>\<tipo>\<AAAA-MM>\<situação>\<arquivo>.xml
    for arquivo in pasta.glob("*/*/*/*/*.xml"):
        situacao_dir, mes_dir, tipo_dir, cnpj_dir = (arquivo.parents[i].name for i in range(4))
        if tipo != "Todos" and tipo_dir != tipo:
            continue
        if (inicio and mes_dir < inicio) or (fim and mes_dir > fim):
            continue
        if "evento" in arquivo.stem.lower():
            eventos += 1
            continue
        conteudo = arquivo.read_text(encoding="utf-8", errors="replace")
        valor = _VNF.search(conteudo) or _VCFE.search(conteudo)
        linha = linhas[(_apelido_emitente(cnpj_dir), tipo_dir, mes_dir, situacao_dir)]
        linha["documentos"] += 1
        linha["valor_total"] += float(valor.group(1)) if valor else 0.0
        por_situacao[situacao_dir] += 1

    detalhes = [
        {"emitente": emitente, "tipo": tipo_doc, "mes": mes, "situacao": situacao,
         "documentos": dados["documentos"], "valor_total": round(dados["valor_total"], 2)}
        for (emitente, tipo_doc, mes, situacao), dados in sorted(linhas.items())
    ]
    return {
        "ok": True,
        "origem": "XMLs locais do DigisatWeb Desktop (pasta DFe)",
        "filtro": {"mes_inicio": inicio, "mes_fim": fim, "tipo": tipo},
        "total_documentos": sum(por_situacao.values()),
        "total_por_situacao": dict(por_situacao.most_common()),
        "eventos_vinculados": eventos,
        "detalhes": detalhes[:200],
        "observacao": ("A situação é a pasta em que o Desktop guardou o XML. Os XMLs rejeitados não "
                       "trazem o motivo da rejeição; consulte-o no próprio DigisatWeb. "
                       "Emitentes identificados só pelos 4 últimos dígitos do CNPJ."),
    }
