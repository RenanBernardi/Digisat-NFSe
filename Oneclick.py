import ctypes
import os
import platform
import re
import shutil
import subprocess
import threading
import tkinter as tk
import unicodedata
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox, ttk
from xml.etree import ElementTree as ET

import pymongo
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageTk

VERSAO = "Versão 1.2.2"

# Recursos compartilhados na rede interna
PASTA_REDE = r"\\192.168.0.250\Public\Colaboradores\Suporte\Renan"
PASTA_HOMOLOGACAO = os.path.join(PASTA_REDE, "DigisatHomologacao")
CAMINHO_LOGO = os.path.join(PASTA_HOMOLOGACAO, "logo.png")
CAMINHO_ICONE = os.path.join(PASTA_HOMOLOGACAO, "icone.ico")
CAMINHO_NFSE = os.path.join(PASTA_REDE, "NFSe.jpg")
BAT_SINCRONIZADOR = os.path.join(PASTA_HOMOLOGACAO, "sincronizadormongo.bat")
BAT_REPARO_MONGO = os.path.join(PASTA_HOMOLOGACAO, "repairmongodb.bat")

# Arquivos locais do DigiSat
XML_CIDADES_HOMOLOGADAS = r"C:\DigiSat\SuiteG6\Servidor\Nfse\CidadesHomologadas.xml"
XML_MUNICIPIOS_NACIONAL = r"C:\DigiSat\SuiteG6\Servidor\NfseNacional\MunicipiosConveniados.xml"
PASTA_DADOS = r"C:\DigiSat\SuiteG6\Dados"
PASTA_BACKUP_PADRAO = r"D:\DadosBkp"
PASTAS_PERMISSAO = [r"C:\DigiSat", r"C:\Program Files\TecnoSpeed"]
SERVICOS_DIGISAT = ["MongoDBDigisat", "SincronizadorDigisat"]

URL_MONITOR_PREFEITURAS = "https://monitorprefeituras.webmaniabr.com/v2/components.json"

TOP_COLOR = (1, 144, 246)     # Azul claro (topo)
BOTTOM_COLOR = (5, 25, 49)    # Azul escuro (base)

TIPOS_DISCRIMINADOR = {
    "NFC-e": "NotaFiscalConsumidorEletronica",
    "NF-e Saída": "NotaFiscalEletronicaSaida",
    "NF-e Entrada": "NotaFiscalEletronicaEntrada",
}
TIPOS_BUSCA = ["CF-e", *TIPOS_DISCRIMINADOR]


# ---------------------------------------------------------------------------
# Utilitários gerais
# ---------------------------------------------------------------------------

def tratar_input(texto):
    """Normaliza o texto digitado para o formato das tags dos XMLs (ex.: 'Caxias do Sul - RS' -> 'CAXIASDOSULRS').

    Remove acentos, espaços e qualquer símbolo (hífen, barra, vírgula, apóstrofo, ponto).
    """
    sem_acentos = unicodedata.normalize('NFD', texto or "").encode('ascii', 'ignore').decode('ascii')
    return re.sub(r'[^A-Z0-9]', '', sem_acentos.upper())


def _texto(elemento, tag, padrao="Não informado"):
    """Lê o texto de um subelemento XML sem quebrar quando ele não existe."""
    if elemento is None:
        return padrao
    filho = elemento.find(tag)
    if filho is None or filho.text is None:
        return padrao
    return filho.text.strip()


def executar_em_segundo_plano(tarefa, ao_concluir, botoes=()):
    """Executa `tarefa` numa thread e chama `ao_concluir(resultado, erro)` na thread da interface.

    Evita que a janela congele durante operações demoradas (MongoDB, rede, cópia de arquivos).
    """
    estado = {}

    def worker():
        try:
            estado["resultado"] = tarefa()
        except Exception as exc:  # noqa: BLE001 - o erro é exibido ao usuário
            estado["erro"] = exc

    for botao in botoes:
        botao.config(state="disabled")
    root.config(cursor="watch")
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()

    def verificar():
        if thread.is_alive():
            root.after(150, verificar)
            return
        for botao in botoes:
            botao.config(state="normal")
        root.config(cursor="")
        ao_concluir(estado.get("resultado"), estado.get("erro"))

    root.after(150, verificar)


def mostrar_resultado(linhas, limpar=True):
    """Escreve no painel de resultados. `linhas` é uma lista de (texto, tag ou None)."""
    if limpar:
        resultado_text.delete(1.0, tk.END)
    for texto, tag in linhas:
        if tag:
            resultado_text.insert(tk.END, texto + "\n", tag)
        else:
            resultado_text.insert(tk.END, texto + "\n")
    resultado_text.see("1.0")


def aplicar_icone(janela):
    try:
        if os.path.exists(CAMINHO_ICONE):
            janela.iconbitmap(CAMINHO_ICONE)
    except Exception as exc:
        print(f"Ícone indisponível: {exc}")


# ---------------------------------------------------------------------------
# Consulta de cidades (NFS-e)
# ---------------------------------------------------------------------------

UFS = {"AC", "AL", "AM", "AP", "BA", "CE", "DF", "ES", "GO", "MA", "MG", "MS", "MT", "PA", "PB", "PE",
       "PI", "PR", "RJ", "RN", "RO", "RR", "RS", "SC", "SE", "SP", "TO"}
MAX_CIDADES_LISTADAS = 40


def _nome_cidade(tag):
    """'CAXIASDOSULRS' -> 'CAXIASDOSUL / RS'."""
    return f"{tag[:-2]} / {tag[-2:]}" if len(tag) > 2 and tag[-2:] in UFS else tag


def _sim_nao(valor):
    return {"true": "Sim", "false": "Não"}.get(str(valor).strip().lower(), valor)


def _carregar_xml(caminho):
    try:
        return ET.parse(caminho).getroot()
    except FileNotFoundError:
        raise FileNotFoundError(f"Arquivo não encontrado: {caminho}")


def _buscar_municipios(root_xml, texto, tag_codigo):
    """Retorna todos os municípios que correspondem ao texto digitado.

    Ordem de prioridade: código IBGE exato -> cidade + UF exata -> nomes que começam com o texto
    (cidade de nome exato primeiro) -> nomes que contêm o texto.
    """
    termo = tratar_input(texto)
    if not termo:
        return []
    itens = list(root_xml)
    if termo.isdigit():
        return [item for item in itens if _texto(item, tag_codigo, '') == termo]
    exatos = [item for item in itens if item.tag == termo]
    if exatos:
        return exatos
    encontrados = [item for item in itens if item.tag.startswith(termo)] or \
                  [item for item in itens if termo in item.tag]
    # Ex.: "Porto Alegre" -> PORTOALEGRE/RS antes de PORTOALEGREDOTOCANTINS/TO
    return sorted(encontrados, key=lambda item: (item.tag[:-2] != termo, item.tag))


def _dados_homologada(item):
    return {
        'Cidade': _nome_cidade(item.tag),
        'Padrao': _texto(item, 'Padrao'),
        'ConsultarNotasTomada': _sim_nao(_texto(item, 'ConsultarNotasTomada')),
        'PrestadorObrigatorioTomadas': _sim_nao(_texto(item, 'PrestadorObrigatorioTomadas')),
        'TipoComunicacao': _texto(item, 'TipoComunicacao'),
        'CodigoIBGE': _texto(item, 'CodigoIBGE'),
        'Multiservicos': _sim_nao(_texto(item, 'Multiservicos')),
        'Certificado': _sim_nao(_texto(item, 'Certificado')),
        'Login': _sim_nao(_texto(item, 'Login')),
        'Senha': _sim_nao(_texto(item, 'Senha')),
    }


def _dados_nacional(item):
    convenios = item.find('Convenios')
    # O arquivo do DigiSat grava "AproveitametoDeCreditos" (sem o "n"); aceita as duas grafias.
    aproveitamento = _texto(convenios, 'AproveitamentoDeCreditos', '') or \
                     _texto(convenios, 'AproveitametoDeCreditos', 'Não informado')
    return {
        'Cidade': _nome_cidade(item.tag),
        'CodigoCidade': _texto(item, 'CodigoCidade'),
        'Homologado': _sim_nao(_texto(item, 'Homologado')),
        'Producao': _sim_nao(_texto(item, 'Producao')),
        'EmissorNacional': _sim_nao(_texto(convenios, 'EmissorNacional')),
        'AmbienteNacional': _sim_nao(_texto(convenios, 'AmbienteNacional')),
        'PadraoContribuinteRFB': _sim_nao(_texto(convenios, 'PadraoContribuinteRFB')),
        'MAN': _sim_nao(_texto(convenios, 'MAN')),
        'AproveitamentoDeCreditos': _sim_nao(aproveitamento),
    }


def buscar_cidades_homologadas(cidade_ou_ibge: str):
    root_xml = _carregar_xml(XML_CIDADES_HOMOLOGADAS)
    return [_dados_homologada(item) for item in _buscar_municipios(root_xml, cidade_ou_ibge, 'CodigoIBGE')]


def buscar_cidades_nacional(cidade_ou_codigo: str):
    root_xml = _carregar_xml(XML_MUNICIPIOS_NACIONAL)
    return [_dados_nacional(item) for item in _buscar_municipios(root_xml, cidade_ou_codigo, 'CodigoCidade')]


def obter_info_cidade_homologada(cidade_ou_ibge: str):
    resultados = buscar_cidades_homologadas(cidade_ou_ibge)
    return resultados[0] if resultados else None


def obter_info_cidade_nacional(cidade_ou_codigo: str):
    resultados = buscar_cidades_nacional(cidade_ou_codigo)
    return resultados[0] if resultados else None


def _pesquisar_cidade(funcao_busca, mensagem_nao_encontrada, resumo):
    cidade_ou_codigo = cidade_entry.get().strip()
    if not cidade_ou_codigo:
        mostrar_resultado([("Por favor, informe o nome da cidade + UF ou o código IBGE.", "warning")])
        return
    try:
        resultados = funcao_busca(cidade_ou_codigo)
    except Exception as exc:
        mostrar_resultado([(f"Erro ao ler o arquivo de cidades: {exc}", "error")])
        return

    if not resultados:
        mostrar_resultado([(mensagem_nao_encontrada.format(cidade_ou_codigo), "warning")])
    elif len(resultados) == 1:
        mostrar_resultado([(f"{chave}: {valor}", "ok" if chave == "Cidade" else None)
                           for chave, valor in resultados[0].items()])
    else:
        linhas = [(f"{len(resultados)} cidades encontradas para '{cidade_ou_codigo}'.", "ok"),
                  ("Digite cidade + UF (ou o código IBGE) para ver todos os detalhes.", "warning"), ("", None)]
        linhas += [(resumo(dados), None) for dados in resultados[:MAX_CIDADES_LISTADAS]]
        if len(resultados) > MAX_CIDADES_LISTADAS:
            linhas.append((f"... e mais {len(resultados) - MAX_CIDADES_LISTADAS}. Refine a busca.", "warning"))
        mostrar_resultado(linhas)


def pesquisar_cidade_homologada():
    _pesquisar_cidade(
        buscar_cidades_homologadas, "Cidade ou código IBGE '{}' não homologada.",
        lambda d: f"• {d['Cidade']}  —  IBGE {d['CodigoIBGE']}  |  Padrão: {d['Padrao']}")


def pesquisar_cidade_nacional():
    _pesquisar_cidade(
        buscar_cidades_nacional, "Cidade ou código '{}' não encontrada no Nacional.",
        lambda d: (f"• {d['Cidade']}  —  {d['CodigoCidade']}  |  Emissor Nacional: {d['EmissorNacional']}"
                   f"  |  Ambiente Nacional: {d['AmbienteNacional']}"))


# ---------------------------------------------------------------------------
# Ferramentas de sistema (permissões, serviços, backup, reparo)
# ---------------------------------------------------------------------------

def eh_administrador():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def run_as_administrator(command):
    """Abre um prompt elevado (UAC) que executa o comando e aguarda o usuário ler o resultado."""
    shell32 = ctypes.windll.shell32
    parametros = f'/s /k "{command}"'
    if shell32.ShellExecuteW(None, "runas", "cmd.exe", parametros, None, 1) <= 32:
        raise RuntimeError("Falha ao executar como administrador (UAC negado ou indisponível).")


def executar_comandos(comandos):
    """Executa comandos de shell. Retorna lista de (comando, código, saída) ou None se delegou ao UAC."""
    if not eh_administrador():
        run_as_administrator(" & ".join(comandos))
        return None

    resultados = []
    for comando in comandos:
        proc = subprocess.run(comando, shell=True, capture_output=True,
                              text=True, encoding="cp850", errors="replace")
        saida = (proc.stdout + proc.stderr).strip()
        codigo = proc.returncode
        if comando.startswith("net stop") and "3521" in saida:
            codigo, saida = 0, "Serviço já estava parado."
        resultados.append((comando, codigo, saida))
    return resultados


def _exibir_resultado_comandos(titulo, resultados, erro, mensagem_sucesso):
    if erro:
        messagebox.showerror(titulo, str(erro))
        return
    if resultados is None:
        messagebox.showinfo(titulo, "Comandos enviados para um prompt de administrador.\n"
                                    "Confira o resultado na janela que foi aberta.")
        return
    falhas = [(cmd, cod, saida) for cmd, cod, saida in resultados if cod != 0]
    linhas = [(f"{'OK' if cod == 0 else 'FALHA'} ({cod}): {cmd}", "ok" if cod == 0 else "error")
              for cmd, cod, _ in resultados]
    for cmd, cod, saida in falhas:
        if saida:
            linhas.append((saida[-400:], None))
    mostrar_resultado(linhas)
    if falhas:
        messagebox.showwarning(titulo, f"{len(falhas)} comando(s) falharam. Veja os detalhes no painel.")
    else:
        messagebox.showinfo(titulo, mensagem_sucesso)


def conceder_permissao():
    pastas = [p for p in PASTAS_PERMISSAO if os.path.exists(p)]
    if not pastas:
        messagebox.showwarning("Permissões", "Nenhuma das pastas foi encontrada:\n" + "\n".join(PASTAS_PERMISSAO))
        return
    if not messagebox.askyesno("Permissões", "Conceder controle total para 'Todos' nas pastas abaixo?\n\n"
                                             + "\n".join(pastas)):
        return
    # *S-1-1-0 = grupo "Todos"/"Everyone", independente do idioma do Windows.
    comandos = [f'icacls "{p}" /grant *S-1-1-0:(OI)(CI)F /T /C /Q' for p in pastas]
    executar_em_segundo_plano(
        lambda: executar_comandos(comandos),
        lambda res, err: _exibir_resultado_comandos("Permissões", res, err, "Permissões alteradas :)"),
        botoes=(conceder_permissao_button,),
    )


def parar_servicos():
    if not messagebox.askyesno("Parar Serviços", "Parar os serviços " + ", ".join(SERVICOS_DIGISAT) + "?"):
        return
    comandos = []
    if os.path.exists(BAT_SINCRONIZADOR):
        comandos.append(f'call "{BAT_SINCRONIZADOR}"')
    comandos += [f"net stop {servico}" for servico in SERVICOS_DIGISAT]
    executar_em_segundo_plano(
        lambda: executar_comandos(comandos),
        lambda res, err: _exibir_resultado_comandos("Parar Serviços", res, err, "Serviços parados! :)"),
        botoes=(parar_servicos_button,),
    )


def repair_mongo():
    if not os.path.exists(BAT_REPARO_MONGO):
        messagebox.showerror("Reparar Mongo", f"Script não encontrado ou rede indisponível:\n{BAT_REPARO_MONGO}")
        return
    if not messagebox.askyesno("Reparar Mongo", "Executar o reparo do MongoDB agora?"):
        return
    executar_em_segundo_plano(
        lambda: executar_comandos([f'call "{BAT_REPARO_MONGO}"']),
        lambda res, err: _exibir_resultado_comandos("Reparar Mongo", res, err, "Reparo do Mongo concluído :)"),
        botoes=(repair_mongo_button,),
    )


def servico_em_execucao(nome):
    try:
        proc = subprocess.run(["sc", "query", nome], capture_output=True, text=True,
                              encoding="cp850", errors="replace")
        return "RUNNING" in proc.stdout
    except Exception:
        return False


def executar_backup():
    if not os.path.exists(PASTA_DADOS):
        messagebox.showerror("Backup", f"Pasta de dados não encontrada:\n{PASTA_DADOS}")
        return

    if servico_em_execucao("MongoDBDigisat"):
        if not messagebox.askyesno(
                "Backup", "O serviço MongoDBDigisat está em execução e o backup pode ficar inconsistente.\n"
                          "Recomendado: use 'Parar Serviços' antes.\n\nDeseja continuar mesmo assim?"):
            return

    base = PASTA_BACKUP_PADRAO
    if not os.path.exists(os.path.splitdrive(base)[0] + "\\"):
        base = filedialog.askdirectory(title="Unidade D: não encontrada. Escolha onde salvar o backup")
        if not base:
            return

    destino = os.path.join(base, "Dados_" + datetime.now().strftime("%Y%m%d_%H%M%S"))

    def copiar():
        shutil.copytree(PASTA_DADOS, destino)
        return destino

    def concluir(resultado, erro):
        if erro:
            messagebox.showerror("Backup", f"Erro ao executar o backup: {erro}")
        else:
            mostrar_resultado([(f"Backup salvo em: {resultado}", "ok")])
            messagebox.showinfo("Backup", f"Backup gerado com sucesso! :)\n\n{resultado}")

    mostrar_resultado([("Copiando dados... aguarde.", "warning")])
    executar_em_segundo_plano(copiar, concluir, botoes=(executar_backup_button,))


# ---------------------------------------------------------------------------
# Busca e exportação de XML
# ---------------------------------------------------------------------------

documentos = []
ultima_busca = {}


def _parse_data_usuario(valor, campo):
    valor = valor.strip()
    for formato in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(valor, formato)
        except ValueError:
            continue
    raise ValueError(f"{campo} inválida: '{valor}'. Use AAAA-MM-DD ou DD/MM/AAAA.")


def consultar_documentos_xml(tipo_busca, inicio, fim):
    """Busca no MongoDB os XMLs do tipo e período informados. Retorna lista de dicts simplificados."""
    from assistente_ia.config import MONGODB_URI, MONGODB_DATABASE, MONGODB_COLLECTION
    if not MONGODB_URI:
        raise RuntimeError("Configure MONGODB_URI no arquivo .env antes de buscar XML.")

    filtro = {"DataHoraEmissao": {"$gte": inicio, "$lt": fim + timedelta(days=1)}}
    if tipo_busca == "CF-e":
        filtro["XmlTexto"] = {"$nin": [None, ""]}
    else:
        filtro["Historicos"] = {"$elemMatch": {"Xml": {"$nin": [None, ""]}}}
    projecao = {"XmlTexto": 1, "Historicos.Xml": 1, "ChaveAcesso": 1, "Numero": 1,
                "Situacao.Descricao": 1, "_t": 1}

    encontrados = []
    with pymongo.MongoClient(MONGODB_URI, serverSelectionTimeoutMS=5000) as client:
        collection = client[MONGODB_DATABASE][MONGODB_COLLECTION]
        for documento in collection.find(filtro, projecao):
            if tipo_busca == "CF-e":
                xml = documento.get("XmlTexto")
            else:
                if TIPOS_DISCRIMINADOR[tipo_busca] not in (documento.get("_t") or []):
                    continue
                xmls = [h.get("Xml") for h in documento.get("Historicos") or [] if isinstance(h, dict) and h.get("Xml")]
                # Mantém o comportamento anterior: o último histórico com XML é o que fica no arquivo.
                xml = xmls[-1] if xmls else None
            if not xml:
                continue

            situacao = documento.get("Situacao") or {}
            descricao = str(situacao.get("Descricao") or "") if isinstance(situacao, dict) else ""
            encontrados.append({
                "xml": xml,
                "chave": str(documento.get("ChaveAcesso") or ""),
                "numero": str(documento.get("Numero") or ""),
                "cancelado": tratar_input(descricao).startswith("CANCEL"),
            })
    return encontrados


def buscar():
    tipo_busca = var_tipo_busca.get()
    try:
        inicio = _parse_data_usuario(entry_data_inicio.get(), "Data início")
        fim = _parse_data_usuario(entry_data_fim.get(), "Data fim")
    except ValueError as exc:
        messagebox.showwarning("Aviso", str(exc))
        return
    if fim < inicio:
        messagebox.showwarning("Aviso", "A data fim não pode ser anterior à data início.")
        return

    def concluir(resultado, erro):
        documentos.clear()
        if erro:
            mostrar_resultado([(f"Erro na busca: {erro}", "error")])
            messagebox.showerror("Erro", str(erro))
            return
        documentos.extend(resultado)
        ultima_busca.update(tipo=tipo_busca, inicio=inicio, fim=fim)
        cancelados = sum(1 for d in documentos if d["cancelado"])
        if documentos:
            mostrar_resultado([
                (f"{tipo_busca}: {len(documentos)} documento(s) encontrado(s)", "ok"),
                (f"Período: {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}", None),
                (f"Cancelados: {cancelados}", None),
                ("Clique em 'Exportar XML' para salvar.", None),
            ])
        else:
            mostrar_resultado([(f"Nenhum {tipo_busca} com XML no período informado.", "warning")])

    mostrar_resultado([(f"Buscando {tipo_busca}... aguarde.", "warning")])
    executar_em_segundo_plano(lambda: consultar_documentos_xml(tipo_busca, inicio, fim), concluir,
                              botoes=(button_buscar, button_exportar))


def get_desktop_path():
    if platform.system() == "Windows":
        import winreg
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r'Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders')
            return winreg.QueryValueEx(key, "Desktop")[0]
        except Exception as e:
            messagebox.showerror("Erro", f"Erro ao acessar o caminho da área de trabalho: {str(e)}")
            return None
    home = os.path.expanduser("~")
    desktop = os.path.join(home, "Desktop")
    if not os.path.exists(desktop):
        desktop = os.path.join(home, "Área de Trabalho")
    return desktop


def _nome_seguro(texto):
    return re.sub(r'[^\w.-]', '_', texto)


def exportar():
    if not documentos:
        messagebox.showwarning("Aviso", "Nenhum documento encontrado. Por favor, busque primeiro.")
        return
    desktop_dir = get_desktop_path()
    if desktop_dir is None:
        return

    subpasta = _nome_seguro(f"{ultima_busca['tipo']}_{ultima_busca['inicio']:%Y-%m-%d}_a_{ultima_busca['fim']:%Y-%m-%d}")
    pasta_destino = os.path.join(desktop_dir, "Movimentacoes", subpasta)
    pasta_cancelados = os.path.join(pasta_destino, "Cancelado")
    os.makedirs(pasta_cancelados, exist_ok=True)

    exportados, erros = 0, []
    for indice, documento in enumerate(documentos, start=1):
        try:
            nome = documento["chave"] or f"{ultima_busca['tipo']}_{documento['numero'] or 'sem_numero'}_{indice}"
            pasta = pasta_cancelados if documento["cancelado"] else pasta_destino
            conteudo = documento["xml"]
            if isinstance(conteudo, bytes):
                conteudo = conteudo.decode("utf-8", errors="replace")
            with open(os.path.join(pasta, _nome_seguro(nome) + ".xml"), "w", encoding="utf-8") as arquivo:
                arquivo.write(str(conteudo))
            exportados += 1
        except Exception as e:
            erros.append(f"Nº {documento.get('numero') or '?'}: {e}")

    linhas = [(f"{exportados} XML(s) exportado(s) para:", "ok"), (pasta_destino, None)]
    if erros:
        linhas.append((f"{len(erros)} erro(s):", "error"))
        linhas += [(erro, None) for erro in erros[:20]]
    mostrar_resultado(linhas)

    if erros:
        messagebox.showwarning("Exportação", f"{exportados} exportado(s), {len(erros)} com erro. Veja o painel.")
    else:
        messagebox.showinfo("Sucesso", f"{exportados} XML(s) exportado(s) com sucesso!")
    try:
        os.startfile(pasta_destino)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Monitor de prefeituras
# ---------------------------------------------------------------------------

def configurar_tags():
    """Configura as cores das tags no widget resultado_text"""
    resultado_text.tag_configure("ok", foreground="#7CFC9A", font=("Arial", 10, "bold"))
    resultado_text.tag_configure("warning", foreground="orange", font=("Arial", 10, "bold"))
    resultado_text.tag_configure("error", foreground="#FF6B6B", font=("Arial", 10, "bold"))


def map_status(status_raw: str):
    # normaliza: minúsculas e remove tudo que não é letra (underscore, hífen, espaço, emoji…)
    s = (status_raw or "").strip().lower()
    s_canon = re.sub(r'[^a-z]', '', s)

    if s_canon in ("operational", "up", "available", "ok"):
        return "ok", "Operacional ✅"

    if s_canon in ("partialoutage", "degradedperformance", "minoroutage", "degraded", "partial", "limited", "maintenance", "undermaintenance", "plannedmaintenance"):
        return "warning", "Instabilidade 🟠"

    if s_canon in ("majoroutage", "outage", "down", "unavailable", "incident"):
        return "error", "Indisponível ❌"

    # fallback legível
    legivel = (status_raw or "Indefinido").replace("_", " ").replace("-", " ").title()
    return "warning", legivel


def obter_status_prefeituras():
    resp = requests.get(URL_MONITOR_PREFEITURAS, timeout=10)
    resp.raise_for_status()
    componentes = resp.json().get("components", [])
    ordem = {"error": 0, "warning": 1, "ok": 2}
    itens = []
    for comp in componentes:
        tag, status_legivel = map_status(comp.get("status", "Indefinido"))
        itens.append((comp.get("name", "Desconhecido"), tag, status_legivel))
    # Problemas primeiro, depois em ordem alfabética.
    itens.sort(key=lambda item: (ordem.get(item[1], 1), item[0].lower()))
    return itens


def consultar_api_prefeituras():
    def concluir(itens, erro):
        if erro:
            mostrar_resultado([(f"Erro ao consultar API: {erro}", "error")])
            return
        if not itens:
            mostrar_resultado([("Nenhum componente retornado pela API.", "warning")])
            return
        problemas = sum(1 for _, tag, _ in itens if tag != "ok")
        resumo = (f"{len(itens)} serviço(s), {problemas} com problema "
                  f"(atualizado às {datetime.now():%H:%M})")
        mostrar_resultado([(resumo, "error" if problemas else "ok")]
                          + [(f"{nome}: {status}", tag) for nome, tag, status in itens])

    mostrar_resultado([("Consultando monitor de prefeituras...", "warning")])
    executar_em_segundo_plano(obter_status_prefeituras, concluir, botoes=(consultar_api_button,))


# ---------------------------------------------------------------------------
# Tema visual
# ---------------------------------------------------------------------------

COR_CARD = "#0B2540"
COR_CARD_BORDA = "#1C4569"
COR_INPUT = "#102F4B"
COR_INPUT_BORDA = "#24547C"
COR_TEXTO = "#F2F7FC"
COR_MUTED = "#9DB4C9"
COR_TITULO = "#6ED8F5"
COR_RESULTADO = "#061525"

ESTILOS_BOTAO = {
    # estilo: (fundo, fundo no hover, texto)
    "primario": ("#0798D5", "#0A86BD", "#FFFFFF"),
    "secundario": ("#16405F", "#1F5781", "#FFFFFF"),
    "atencao": ("#33301F", "#47401F", "#F3B95F"),  # ações que alteram o sistema
}
FONTE = "Segoe UI"


def _interpolar(ratio, top_color=TOP_COLOR, bottom_color=BOTTOM_COLOR):
    return tuple(int(t + (b - t) * ratio) for t, b in zip(top_color, bottom_color))


def create_gradient(width, height):
    base = Image.new('RGB', (width, height))
    for y in range(height):
        base.paste(_interpolar(y / (height - 1)), (0, y, width, y + 1))
    return base


def get_gradient_color(y, height, top_color=TOP_COLOR, bottom_color=BOTTOM_COLOR):
    r, g, b = _interpolar(y / (height - 1), top_color, bottom_color)
    return f'#{r:02x}{g:02x}{b:02x}'


def _fonte_pil(tamanho, negrito=False):
    nomes = ["segoeuib.ttf", "arialbd.ttf"] if negrito else ["segoeui.ttf", "arial.ttf"]
    for nome in nomes:
        try:
            return ImageFont.truetype(nome, tamanho)
        except OSError:
            continue
    return ImageFont.load_default()


def _hex_rgb(cor):
    cor = cor.lstrip("#")
    return tuple(int(cor[i:i + 2], 16) for i in (0, 2, 4))


def _abrir_logo(caminho, altura_max, largura_max):
    """Abre a logo recortando a margem transparente e mantendo a proporção original."""
    try:
        with Image.open(caminho) as imagem:
            logo = imagem.convert("RGBA")
    except Exception as exc:
        print(f"Logo indisponível ({caminho}): {exc}")
        return None
    caixa = logo.getchannel("A").getbbox()
    if caixa:
        logo = logo.crop(caixa)
    escala = min(altura_max / logo.height, largura_max / logo.width)
    return logo.resize((max(1, round(logo.width * escala)), max(1, round(logo.height * escala))), Image.LANCZOS)


def _texto_centralizado(desenho, largura, y, texto, fonte, cor):
    caixa = desenho.textbbox((0, 0), texto, font=fonte)
    desenho.text(((largura - (caixa[2] - caixa[0])) / 2 - caixa[0], y), texto, font=fonte, fill=cor)


def montar_fundo(largura, altura, cartoes=(), logo_area=None, textos=(), selo=None):
    """Gera o fundo da janela: degradê + cartões arredondados com sombra + logo e textos com transparência real.

    Tudo é desenhado numa única imagem, então a logo e os textos se fundem ao degradê sem "caixas".
    cartoes: lista de (x0, y0, x1, y1); logo_area: (y, altura_max, largura_max);
    textos: lista de (y, texto, tamanho, negrito, cor); selo: (caminho, x, y, altura) para a imagem NFS-e.
    """
    fundo = create_gradient(largura, altura).convert("RGBA")
    escala = 3  # super-amostragem para cantos suaves

    if cartoes:
        sombra = Image.new("RGBA", (largura, altura), (0, 0, 0, 0))
        desenho_sombra = ImageDraw.Draw(sombra)
        for x0, y0, x1, y1 in cartoes:
            desenho_sombra.rounded_rectangle((x0, y0 + 4, x1, y1 + 6), radius=14, fill=(0, 8, 20, 120))
        fundo = Image.alpha_composite(fundo, sombra.filter(ImageFilter.GaussianBlur(6)))

        camada = Image.new("RGBA", (largura * escala, altura * escala), (0, 0, 0, 0))
        desenho = ImageDraw.Draw(camada)
        for x0, y0, x1, y1 in cartoes:
            desenho.rounded_rectangle([c * escala for c in (x0, y0, x1, y1)], radius=12 * escala,
                                      fill=_hex_rgb(COR_CARD) + (255,), outline=_hex_rgb(COR_CARD_BORDA) + (255,),
                                      width=escala)
        fundo = Image.alpha_composite(fundo, camada.resize((largura, altura), Image.LANCZOS))

    desenho = ImageDraw.Draw(fundo)
    if logo_area:
        y_logo, altura_max, largura_max = logo_area
        logo = _abrir_logo(CAMINHO_LOGO, altura_max, largura_max)
        if logo:
            fundo.alpha_composite(logo, ((largura - logo.width) // 2, y_logo))
        else:
            _texto_centralizado(desenho, largura, y_logo + altura_max // 4, "DigiSat",
                                _fonte_pil(altura_max // 2, True), (255, 255, 255))

    for y, texto, tamanho, negrito, cor in textos:
        _texto_centralizado(desenho, largura, y, texto, _fonte_pil(tamanho, negrito), cor)

    if selo:
        caminho, x, y, altura_selo = selo
        try:
            with Image.open(caminho) as imagem:
                img = imagem.convert("RGBA")
            img = img.resize((round(img.width * altura_selo / img.height), altura_selo), Image.LANCZOS)
            mascara = Image.new("L", (img.width * escala, img.height * escala), 0)
            ImageDraw.Draw(mascara).rounded_rectangle((0, 0, *mascara.size), radius=6 * escala, fill=255)
            img.putalpha(mascara.resize(img.size, Image.LANCZOS))
            fundo.alpha_composite(img, (x, y))
        except Exception as exc:
            print(f"Selo indisponível ({caminho}): {exc}")

    return ImageTk.PhotoImage(fundo.convert("RGB"))


def configurar_estilo_ttk(janela):
    style = ttk.Style(janela)
    style.theme_use('clam')
    style.configure("Dark.TCombobox", fieldbackground=COR_INPUT, background=ESTILOS_BOTAO["secundario"][0],
                    foreground=COR_TEXTO, arrowcolor=COR_TEXTO, bordercolor=COR_INPUT_BORDA,
                    lightcolor=COR_INPUT, darkcolor=COR_INPUT, padding=4)
    style.map("Dark.TCombobox",
              fieldbackground=[("readonly", COR_INPUT)], foreground=[("readonly", COR_TEXTO)],
              selectbackground=[("readonly", COR_INPUT)], selectforeground=[("readonly", COR_TEXTO)],
              bordercolor=[("focus", ESTILOS_BOTAO["primario"][0])],
              background=[("active", ESTILOS_BOTAO["secundario"][1])])
    janela.option_add("*TCombobox*Listbox.background", COR_INPUT)
    janela.option_add("*TCombobox*Listbox.foreground", COR_TEXTO)
    janela.option_add("*TCombobox*Listbox.selectBackground", ESTILOS_BOTAO["primario"][0])
    janela.option_add("*TCombobox*Listbox.font", (FONTE, 10))
    style.configure("Dark.Vertical.TScrollbar", background=ESTILOS_BOTAO["secundario"][0],
                    troughcolor=COR_RESULTADO, bordercolor=COR_RESULTADO, arrowcolor=COR_TEXTO,
                    lightcolor=ESTILOS_BOTAO["secundario"][0], darkcolor=ESTILOS_BOTAO["secundario"][0])
    style.map("Dark.Vertical.TScrollbar", background=[("active", ESTILOS_BOTAO["secundario"][1])])


def criar_botao(parent, texto, comando, estilo="secundario", **kwargs):
    fundo, hover, cor_texto = ESTILOS_BOTAO[estilo]
    botao = tk.Button(parent, text=texto, command=comando, bg=fundo, fg=cor_texto,
                      activebackground=hover, activeforeground=cor_texto, disabledforeground="#7F98AF",
                      relief="flat", bd=0, highlightthickness=0, cursor="hand2",
                      font=(FONTE, 9, "bold"), padx=10, pady=7, **kwargs)
    botao.bind("<Enter>", lambda _e: str(botao["state"]) != "disabled" and botao.config(bg=hover))
    botao.bind("<Leave>", lambda _e: botao.config(bg=fundo))
    return botao


def criar_entrada(parent, **kwargs):
    return tk.Entry(parent, bg=COR_INPUT, fg=COR_TEXTO, insertbackground=COR_TEXTO, relief="flat",
                    highlightthickness=1, highlightbackground=COR_INPUT_BORDA,
                    highlightcolor=ESTILOS_BOTAO["primario"][0], font=(FONTE, 10), **kwargs)


def criar_rotulo(parent, texto, muted=False, tamanho=9, negrito=False):
    return tk.Label(parent, text=texto, bg=COR_CARD, fg=COR_MUTED if muted else COR_TEXTO,
                    font=(FONTE, tamanho, "bold" if negrito else "normal"), anchor="w")


def criar_cartao(janela, caixa, titulo):
    """Frame dentro do cartão desenhado no fundo (mesma cor sólida, sem emendas visíveis)."""
    x0, y0, x1, y1 = caixa
    frame = tk.Frame(janela, bg=COR_CARD)
    frame.place(x=x0 + 16, y=y0 + 12, width=x1 - x0 - 32, height=y1 - y0 - 24)
    tk.Label(frame, text=titulo.upper(), bg=COR_CARD, fg=COR_TITULO, font=(FONTE, 9, "bold"),
             anchor="w").grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 6))
    return frame


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------

def senha_alternada(momento=None):
    now = momento or datetime.now()
    # Senha temporária: DDMMHHmm
    return f"{now.day:02d}{now.month:02d}{now.hour:02d}{now.minute:02d}"


def senha_valida(senha):
    """Aceita a senha do minuto atual ou do minuto anterior (evita falha na virada do minuto)."""
    agora = datetime.now()
    return senha in (senha_alternada(agora), senha_alternada(agora - timedelta(minutes=1)))


def fazer_login():
    estado = {"sucesso": False}
    largura, altura = 460, 520
    cartao = (50, 172, 410, 398)

    login_window = tk.Tk()
    login_window.title("OneClick | Login")
    configurar_estilo_ttk(login_window)
    login_window.fundo = montar_fundo(
        largura, altura, cartoes=[cartao], logo_area=(52, 80, 260),
        textos=[(142, "Central de Ferramentas do Suporte", 11, False, (220, 235, 248)),
                (446, "Uso exclusivo interno suporte", 9, True, (230, 238, 246)),
                (466, "Desenvolvido por Renan Bernardi Haefliger", 9, False, (175, 195, 214)),
                (486, VERSAO, 9, False, (140, 165, 190))])
    tk.Label(login_window, image=login_window.fundo, bd=0).place(x=0, y=0, relwidth=1, relheight=1)

    frame = criar_cartao(login_window, cartao, "Acesso restrito")
    frame.columnconfigure(0, weight=1)
    criar_rotulo(frame, "Usuário").grid(row=1, column=0, sticky="w")
    entry_usuario = criar_entrada(frame)
    entry_usuario.grid(row=2, column=0, sticky="ew", ipady=5, pady=(2, 10))
    criar_rotulo(frame, "Senha").grid(row=3, column=0, sticky="w")
    entry_senha = criar_entrada(frame, show="•")
    entry_senha.grid(row=4, column=0, sticky="ew", ipady=5, pady=(2, 16))

    def tentar_login(_event=None):
        if entry_usuario.get().strip().lower() == "suporte" and senha_valida(entry_senha.get().strip()):
            estado["sucesso"] = True
            login_window.destroy()
        else:
            messagebox.showerror("Erro", "Credenciais inválidas. Tente novamente.", parent=login_window)
            entry_senha.delete(0, tk.END)
            entry_senha.focus_set()

    criar_botao(frame, "Entrar", tentar_login, "primario").grid(row=5, column=0, sticky="ew")

    entry_usuario.bind("<Return>", lambda _e: entry_senha.focus_set())
    entry_senha.bind("<Return>", tentar_login)
    entry_usuario.focus_set()

    login_window.protocol("WM_DELETE_WINDOW", login_window.destroy)
    aplicar_icone(login_window)
    _centralizar(login_window, largura, altura)
    login_window.resizable(False, False)
    login_window.mainloop()

    return estado["sucesso"]


def _centralizar(janela, largura, altura):
    x = max(0, (janela.winfo_screenwidth() - largura) // 2)
    y = max(0, (janela.winfo_screenheight() - altura) // 2 - 20)
    janela.geometry(f"{largura}x{altura}+{x}+{y}")


# ---------------------------------------------------------------------------
# Janela principal
# ---------------------------------------------------------------------------

def abrir_janela_assistente():
    try:
        from assistente_ia.interface import abrir_assistente
        abrir_assistente(root)
    except Exception as e:
        messagebox.showerror("Assistente IA", f"Não foi possível abrir o assistente: {e}")


def limpar_resultado():
    resultado_text.delete(1.0, tk.END)


if __name__ == "__main__":
    if not fazer_login():
        print("Não logado")
        raise SystemExit(0)

    LARGURA, ALTURA = 760, 740
    CARD_CIDADES = (20, 124, 740, 206)
    CARD_XML = (20, 218, 374, 444)
    CARD_FERRAMENTAS = (386, 218, 740, 444)
    CARD_RESULTADOS = (20, 456, 740, 668)

    root = tk.Tk()
    root.title("OneClick")
    configurar_estilo_ttk(root)
    root.fundo = montar_fundo(
        LARGURA, ALTURA,
        cartoes=[CARD_CIDADES, CARD_XML, CARD_FERRAMENTAS, CARD_RESULTADOS],
        logo_area=(16, 72, 240),
        textos=[(94, "Central de Ferramentas do Suporte", 11, False, (220, 235, 248)),
                (684, "Desenvolvido por Renan Bernardi Haefliger", 9, True, (225, 235, 245)),
                (704, f"{VERSAO}  •  Uso exclusivo interno suporte", 9, False, (150, 175, 198))],
        selo=(CAMINHO_NFSE, 20, 686, 38))
    tk.Label(root, image=root.fundo, bd=0).place(x=0, y=0, relwidth=1, relheight=1)
    aplicar_icone(root)

    # --- Cartão: Consulta de cidades NFS-e
    frame_cidades = criar_cartao(root, CARD_CIDADES, "Consulta de cidades NFS-e")
    frame_cidades.columnconfigure(1, weight=1)
    criar_rotulo(frame_cidades, "Cidade + UF ou código IBGE").grid(row=1, column=0, sticky="w", padx=(0, 10))
    cidade_entry = criar_entrada(frame_cidades)
    cidade_entry.grid(row=1, column=1, sticky="ew", ipady=5, padx=(0, 10))
    cidade_entry.bind("<Return>", lambda event: pesquisar_cidade_homologada())
    cidade_entry.focus_set()
    criar_botao(frame_cidades, "Cidades Homologadas", pesquisar_cidade_homologada, "primario").grid(
        row=1, column=2, padx=(0, 8))
    criar_botao(frame_cidades, "Emissor Nacional", pesquisar_cidade_nacional, "secundario").grid(row=1, column=3)

    # --- Cartão: Busca de XML
    frame_xml = criar_cartao(root, CARD_XML, "Busca e exportação de XML")
    frame_xml.columnconfigure(1, weight=1)
    var_tipo_busca = tk.StringVar(value="CF-e")
    criar_rotulo(frame_xml, "Tipo de documento").grid(row=1, column=0, sticky="w", pady=4)
    ttk.Combobox(frame_xml, textvariable=var_tipo_busca, values=TIPOS_BUSCA, state="readonly",
                 style="Dark.TCombobox", font=(FONTE, 10)).grid(row=1, column=1, sticky="ew", pady=4)

    criar_rotulo(frame_xml, "Data início").grid(row=2, column=0, sticky="w", pady=4)
    entry_data_inicio = criar_entrada(frame_xml)
    entry_data_inicio.grid(row=2, column=1, sticky="ew", ipady=4, pady=4)

    criar_rotulo(frame_xml, "Data fim").grid(row=3, column=0, sticky="w", pady=4)
    entry_data_fim = criar_entrada(frame_xml)
    entry_data_fim.grid(row=3, column=1, sticky="ew", ipady=4, pady=4)

    criar_rotulo(frame_xml, "Formato: AAAA-MM-DD ou DD/MM/AAAA", muted=True, tamanho=8).grid(
        row=4, column=0, columnspan=2, sticky="w", pady=(0, 8))

    # Período padrão: do primeiro dia do mês até hoje
    hoje = datetime.now()
    entry_data_inicio.insert(0, hoje.replace(day=1).strftime("%Y-%m-%d"))
    entry_data_fim.insert(0, hoje.strftime("%Y-%m-%d"))
    entry_data_fim.bind("<Return>", lambda event: buscar())

    botoes_xml = tk.Frame(frame_xml, bg=COR_CARD)
    botoes_xml.grid(row=5, column=0, columnspan=2, sticky="ew")
    botoes_xml.columnconfigure((0, 1), weight=1, uniform="xml")
    button_buscar = criar_botao(botoes_xml, "Buscar XML", buscar, "primario")
    button_buscar.grid(row=0, column=0, sticky="ew", padx=(0, 5))
    button_exportar = criar_botao(botoes_xml, "Exportar XML", exportar, "secundario")
    button_exportar.grid(row=0, column=1, sticky="ew", padx=(5, 0))

    # --- Cartão: Ferramentas do sistema
    frame_ferramentas = criar_cartao(root, CARD_FERRAMENTAS, "Ferramentas do sistema")
    frame_ferramentas.columnconfigure((0, 1), weight=1, uniform="ferr")
    frame_ferramentas.rowconfigure((1, 2, 3), weight=1)

    assistente_ia_button = criar_botao(frame_ferramentas, "Assistente IA", abrir_janela_assistente, "primario")
    consultar_api_button = criar_botao(frame_ferramentas, "Status Prefeituras", consultar_api_prefeituras)
    executar_backup_button = criar_botao(frame_ferramentas, "Fazer Backup", executar_backup)
    repair_mongo_button = criar_botao(frame_ferramentas, "Reparar Mongo", repair_mongo, "atencao")
    parar_servicos_button = criar_botao(frame_ferramentas, "Parar Serviços", parar_servicos, "atencao")
    conceder_permissao_button = criar_botao(frame_ferramentas, "Conceder Permissões", conceder_permissao, "atencao")

    grade = [(assistente_ia_button, consultar_api_button),
             (executar_backup_button, repair_mongo_button),
             (parar_servicos_button, conceder_permissao_button)]
    for linha, (esquerda, direita) in enumerate(grade, start=1):
        esquerda.grid(row=linha, column=0, sticky="nsew", padx=(0, 5), pady=4)
        direita.grid(row=linha, column=1, sticky="nsew", padx=(5, 0), pady=4)

    # --- Cartão: Resultados
    frame_resultados = criar_cartao(root, CARD_RESULTADOS, "Resultados")
    frame_resultados.columnconfigure(0, weight=1)
    frame_resultados.rowconfigure(1, weight=1)
    tk.Button(frame_resultados, text="Limpar", command=limpar_resultado, bg=COR_CARD, fg=COR_MUTED,
              activebackground=COR_CARD, activeforeground=COR_TEXTO, relief="flat", bd=0,
              highlightthickness=0, cursor="hand2", font=(FONTE, 8, "bold")).grid(
        row=0, column=0, columnspan=2, sticky="e", pady=(0, 6))

    resultado_text = tk.Text(frame_resultados, wrap="word", relief="flat", bd=0, padx=12, pady=10,
                             bg=COR_RESULTADO, fg=COR_TEXTO, insertbackground=COR_TEXTO,
                             font=(FONTE, 10), highlightthickness=0)
    resultado_text.grid(row=1, column=0, sticky="nsew")
    resultado_scroll = ttk.Scrollbar(frame_resultados, orient="vertical", command=resultado_text.yview,
                                     style="Dark.Vertical.TScrollbar")
    resultado_scroll.grid(row=1, column=1, sticky="ns")
    resultado_text.configure(yscrollcommand=resultado_scroll.set)

    configurar_tags()

    _centralizar(root, LARGURA, ALTURA)
    root.resizable(False, False)
    root.mainloop()
