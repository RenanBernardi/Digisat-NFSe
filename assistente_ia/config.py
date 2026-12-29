"""Configuração do Assistente IA do OneClick (Claude + MongoDB + DigisatWeb)."""
from datetime import date
from pathlib import Path
import os
import sys

from dotenv import load_dotenv

# No Oneclick.exe (PyInstaller) o código roda de uma pasta temporária; o .env fica ao lado do .exe.
if getattr(sys, "frozen", False):
    ROOT_DIR = Path(sys.executable).resolve().parent
else:
    ROOT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(ROOT_DIR / ".env")


def _bool_env(nome: str, padrao: bool) -> bool:
    valor = os.getenv(nome, "").strip().lower()
    return padrao if not valor else valor in ("1", "true", "sim", "yes", "on")


# --- Claude (Anthropic) ---
# Credencial: ANTHROPIC_API_KEY no .env, ou login pelo navegador com `ant auth login`
# (nesse caso deixe ANTHROPIC_API_KEY vazia; a SDK encontra a credencial sozinha).
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "").strip() or "claude-opus-5-5"
# Profundidade de raciocínio: low | medium | high | xhigh | max
CLAUDE_EFFORT = os.getenv("CLAUDE_EFFORT", "").strip().lower() or "medium"

# --- MongoDB local (SuiteG6) ---
MONGODB_URI = os.getenv("MONGODB_URI", "").strip()
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "DigisatServer").strip() or "DigisatServer"
MONGODB_COLLECTION = os.getenv("MONGODB_COLLECTION", "Movimentacoes").strip() or "Movimentacoes"

# --- DigisatWeb ---
DIGISATWEB_URL = os.getenv("DIGISATWEB_URL", "").strip() or "https://192.168.0.218"
# Servidor interno usa certificado próprio; nenhuma credencial é enviada nas verificações.
DIGISATWEB_VERIFICAR_SSL = _bool_env("DIGISATWEB_VERIFICAR_SSL", False)
DIGISATWEB_DESKTOP_DIR = (os.getenv("DIGISATWEB_DESKTOP_DIR", "").strip()
                          or r"C:\Program Files\DigiSat Tecnologia LTDA\DigisatWeb Desktop")
DIGISATWEB_GERENCIADOR_DIR = (os.getenv("DIGISATWEB_GERENCIADOR_DIR", "").strip()
                              or r"C:\Program Files (x86)\DigiSat Tecnologia LTDA\Gerenciador Digisatweb")

SYSTEM_INSTRUCTIONS = """Você é o Assistente IA do OneClick, ferramenta interna do suporte técnico da DigiSat, \
usada por técnicos para diagnosticar instalações de clientes. Responda em português brasileiro, de forma \
técnica, objetiva e organizada (listas curtas quando ajudarem a leitura).

Fontes que você pode consultar por ferramentas, todas somente leitura:
- consultar_movimentacoes: metadados de CF-e, NFC-e e NF-e no MongoDB local do SuiteG6 (até 90 dias por consulta; \
para períodos maiores, faça várias consultas e some os resultados).
- status_servidor_digisatweb: se o servidor DigisatWeb está online, a latência e a versão.
- diagnostico_gerenciador_digisatweb: processos, configuração e erros recentes do Gerenciador DigisatWeb e do \
DigisatWeb Desktop instalados nesta máquina.
- resumo_dfe_digisatweb: contagem dos XMLs que o DigisatWeb Desktop guardou localmente, por emitente, tipo, \
mês e situação.

Como trabalhar:
- Use as ferramentas sempre que a pergunta depender de dados; não invente números nem diga que consultou algo \
que não consultou. Informe a fonte e o período usados.
- Em diagnósticos, aponte a causa provável e o próximo passo prático para o técnico (ex.: reiniciar o \
Gerenciador, conferir rede/VPN, revisar a assinatura do SAT).
- Os dados chegam com CNPJ, CPF, chaves de acesso e IDs mascarados; não tente reconstruí-los e não peça senhas, \
tokens, chave mestra ou XML integral.
- Você não emite, cancela, altera, exclui nem exporta documentos, e não executa comandos no computador. Se \
pedirem isso, explique que o assistente é somente consulta e indique a função do OneClick ou do DigisatWeb que \
faz a tarefa."""


def montar_instrucoes() -> list[dict]:
    """Instruções do sistema: bloco fixo (cacheável) + bloco com a data de hoje."""
    hoje = date.today()
    return [
        {"type": "text", "text": SYSTEM_INSTRUCTIONS},
        {"type": "text", "text": (
            f"Data de hoje: {hoje:%Y-%m-%d} ({hoje:%d/%m/%Y}). Use-a para converter períodos relativos "
            "('este mês', 'últimos 7 dias', 'mês passado') em datas exatas antes de chamar as ferramentas."
        )},
    ]
