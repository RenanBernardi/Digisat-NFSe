"""Janela do Assistente IA do OneClick, usando o Claude (Anthropic) com ferramentas somente leitura."""
from __future__ import annotations

import queue
import threading
import tkinter as tk
from tkinter import messagebox

from .config import ANTHROPIC_API_KEY, CLAUDE_EFFORT, CLAUDE_MODEL, montar_instrucoes
from .ferramentas import ROTULOS, TOOLS, executar_ferramenta

MAX_RODADAS_FERRAMENTAS = 8
MAX_TOKENS = 64000
# Se o modelo principal recusar uma solicitação por política, a API refaz a resposta
# automaticamente num modelo alternativo adequado, na mesma chamada.
BETAS = ["server-side-fallback-2026-07-01"]

ATALHOS = [
    ("Status DigisatWeb", "O servidor DigisatWeb está online? Informe latência e versão."),
    ("Diagnóstico Gerenciador", "Faça um diagnóstico do Gerenciador DigisatWeb e do Desktop nos últimos 7 dias "
                                "e diga o que o técnico deve verificar."),
    ("XMLs do mês", "Resuma os XMLs locais do DigisatWeb Desktop deste mês por situação."),
    ("NFC-e no mês", "Quantas NFC-e foram emitidas neste mês no SuiteG6? Separe por situação."),
]

# A SDK é importada em segundo plano: na unidade de rede o primeiro import pode levar minutos.
_sdk: dict = {}
_sdk_pronta = threading.Event()


def _carregar_sdk() -> None:
    try:
        import anthropic
        _sdk["anthropic"] = anthropic
        _sdk["cliente"] = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY) if ANTHROPIC_API_KEY else anthropic.Anthropic()
    except Exception as exc:  # noqa: BLE001 - mostrado ao usuário na janela
        _sdk["erro"] = exc
    finally:
        _sdk_pronta.set()


def _mensagem_erro(exc: Exception) -> str:
    anthropic = _sdk.get("anthropic")
    if anthropic is not None:
        credenciais = getattr(anthropic, "CredentialsError", ())
        if credenciais and isinstance(exc, credenciais):
            return ("Nenhuma credencial do Claude encontrada. Rode `ant auth login` neste computador "
                    "ou preencha ANTHROPIC_API_KEY no .env.")
        if isinstance(exc, anthropic.AuthenticationError):
            return "Credencial do Claude inválida. Revise ANTHROPIC_API_KEY no .env ou rode `ant auth login`."
        if isinstance(exc, anthropic.PermissionDeniedError):
            return "A credencial não tem permissão para usar este modelo."
        if isinstance(exc, anthropic.NotFoundError):
            return f"Modelo não encontrado: {CLAUDE_MODEL}. Revise CLAUDE_MODEL no .env."
        if isinstance(exc, anthropic.RateLimitError):
            return "Limite de uso do Claude atingido. Aguarde alguns instantes e tente de novo."
        if isinstance(exc, anthropic.APIConnectionError):
            return "Sem conexão com a API do Claude. Verifique a internet/proxy."
        if isinstance(exc, anthropic.APIStatusError):
            return f"Erro da API do Claude (HTTP {exc.status_code}): {getattr(exc, 'message', exc)}"
    texto = str(exc)
    if "authentication" in texto.lower() or "api_key" in texto.lower():
        return ("Nenhuma credencial do Claude encontrada. Rode `ant auth login` neste computador "
                "ou preencha ANTHROPIC_API_KEY no .env.")
    return texto


class AssistenteIAWindow:
    BG = "#071B30"
    PANEL = "#0B2540"
    TEXT = "#F2F7FC"
    MUTED = "#9DB4C9"
    ACCENT = "#0798D5"
    SECUNDARIO = "#16405F"

    def __init__(self, parent: tk.Misc):
        self.window = tk.Toplevel(parent)
        self.window.title("OneClick | Assistente IA (Claude)")
        self.window.geometry("820x660")
        self.window.minsize(640, 500)
        self.window.configure(bg=self.BG)

        self.messages: list[dict] = []
        self.events: queue.Queue[tuple] = queue.Queue()
        self.pending_prompt = ""
        self.ocupado = False
        self._resposta_iniciada = False

        self._build_ui()
        self.window.after(100, self._process_events)
        self.window.protocol("WM_DELETE_WINDOW", self.window.destroy)
        self.entry.focus_set()

        self._append("SISTEMA", f"Claude ({CLAUDE_MODEL}, esforço {CLAUDE_EFFORT}). Consultas somente leitura "
                                "ao MongoDB do SuiteG6 e ao DigisatWeb.")
        if not _sdk_pronta.is_set() and not _sdk:
            self._append("SISTEMA", "Carregando a biblioteca do Claude... você já pode digitar a pergunta.")
            threading.Thread(target=self._aguardar_sdk, daemon=True).start()

    # ------------------------------------------------------------------ UI
    def _botao(self, parent, texto, comando, cor):
        return tk.Button(parent, text=texto, command=comando, bg=cor, fg="white", activebackground="#0A86BD",
                         activeforeground="white", relief="flat", bd=0, cursor="hand2",
                         padx=12, pady=7, font=("Segoe UI", 9, "bold"), disabledforeground="#7F98AF")

    def _build_ui(self) -> None:
        header = tk.Frame(self.window, bg=self.PANEL, padx=18, pady=12)
        header.pack(fill="x", padx=14, pady=(14, 8))
        tk.Label(header, text="ASSISTENTE IA", bg=self.PANEL, fg=self.TEXT,
                 font=("Segoe UI", 15, "bold")).pack(anchor="w")
        tk.Label(header, text="Claude • MongoDB SuiteG6 • DigisatWeb  —  somente leitura",
                 bg=self.PANEL, fg=self.MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(2, 0))

        self.chat = tk.Text(self.window, wrap="word", state="disabled", relief="flat", bd=0,
                            bg="#061525", fg=self.TEXT, insertbackground=self.TEXT,
                            font=("Segoe UI", 10), padx=14, pady=12, highlightthickness=0)
        self.chat.pack(fill="both", expand=True, padx=14, pady=(0, 8))
        self.chat.tag_configure("system", foreground="#6ED8F5", font=("Segoe UI", 9, "bold"))
        self.chat.tag_configure("user", foreground="#F1C36D", font=("Segoe UI", 9, "bold"))
        self.chat.tag_configure("assistant", foreground="#8DE0B2", font=("Segoe UI", 9, "bold"))
        self.chat.tag_configure("tool", foreground=self.MUTED, font=("Segoe UI", 9, "italic"),
                                lmargin1=4, lmargin2=4)
        self.chat.tag_configure("body", foreground=self.TEXT, lmargin1=4, lmargin2=4, spacing3=4)

        atalhos = tk.Frame(self.window, bg=self.BG)
        atalhos.pack(fill="x", padx=14, pady=(0, 6))
        self.botoes_atalho = []
        for rotulo, pergunta in ATALHOS:
            botao = self._botao(atalhos, rotulo, lambda p=pergunta: self.send(p), self.SECUNDARIO)
            botao.configure(font=("Segoe UI", 8, "bold"), pady=4)
            botao.pack(side="left", padx=(0, 6))
            self.botoes_atalho.append(botao)

        composer = tk.Frame(self.window, bg=self.PANEL, padx=10, pady=10)
        composer.pack(fill="x", padx=14, pady=(0, 14))
        self.entry = tk.Entry(composer, bg="#102F4B", fg=self.TEXT, insertbackground=self.TEXT,
                              relief="flat", font=("Segoe UI", 10), highlightthickness=1,
                              highlightbackground="#24547C", highlightcolor=self.ACCENT)
        self.entry.pack(side="left", fill="x", expand=True, ipady=9, padx=(0, 8))
        self.entry.bind("<Return>", lambda _event: self.send())
        self.send_button = self._botao(composer, "Enviar", self.send, self.ACCENT)
        self.send_button.pack(side="right")
        self.clear_button = self._botao(composer, "Nova conversa", self.nova_conversa, self.SECUNDARIO)
        self.clear_button.pack(side="right", padx=(0, 8))

    def _inserir(self, texto: str, tag: str) -> None:
        self.chat.configure(state="normal")
        self.chat.insert("end", texto, tag)
        self.chat.see("end")
        self.chat.configure(state="disabled")

    def _append(self, sender: str, content: str) -> None:
        tag = {"SISTEMA": "system", "VOCÊ": "user", "CLAUDE": "assistant"}.get(sender, "system")
        self._inserir(f"{sender}\n", tag)
        self._inserir(content.strip() + "\n\n", "body")

    def _set_busy(self, busy: bool) -> None:
        self.ocupado = busy
        estado = "disabled" if busy else "normal"
        self.send_button.configure(state=estado, text="Consultando..." if busy else "Enviar")
        self.entry.configure(state=estado)
        self.clear_button.configure(state=estado)
        for botao in self.botoes_atalho:
            botao.configure(state=estado)
        if not busy:
            self.entry.focus_set()

    # ------------------------------------------------------------- ações
    def _aguardar_sdk(self) -> None:
        _sdk_pronta.wait()
        self.events.put(("sdk",))

    def send(self, prompt: str | None = None) -> None:
        if self.ocupado:
            return
        prompt = (prompt if prompt is not None else self.entry.get()).strip()
        if not prompt:
            return
        self.entry.delete(0, "end")
        self._append("VOCÊ", prompt)
        self.pending_prompt = prompt
        self._resposta_iniciada = False
        # A thread trabalha numa cópia; o histórico oficial só muda se a resposta terminar bem.
        historico = [*self.messages, {"role": "user", "content": prompt}]
        self._set_busy(True)
        threading.Thread(target=self._request_claude, args=(historico,), daemon=True).start()

    def nova_conversa(self) -> None:
        if self.ocupado:
            return
        self.messages = []
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self._append("SISTEMA", "Nova conversa iniciada.")
        self.entry.focus_set()

    # ----------------------------------------------------- chamada à API
    def _request_claude(self, historico: list[dict]) -> None:
        try:
            if not _sdk_pronta.is_set():
                self.events.put(("tool", "Aguardando a biblioteca do Claude terminar de carregar..."))
            _sdk_pronta.wait()
            if "erro" in _sdk:
                raise _sdk["erro"]
            cliente = _sdk["cliente"]
            falhas_json = 0

            for _ in range(MAX_RODADAS_FERRAMENTAS):
                try:
                    with cliente.beta.messages.stream(
                        model=CLAUDE_MODEL,
                        max_tokens=MAX_TOKENS,
                        system=montar_instrucoes(),
                        tools=TOOLS,
                        messages=historico,
                        thinking={"type": "adaptive"},
                        output_config={"effort": CLAUDE_EFFORT},
                        cache_control={"type": "ephemeral"},
                        betas=BETAS,
                        fallbacks="default",
                    ) as stream:
                        for evento in stream:
                            if evento.type == "text" and evento.text:
                                self.events.put(("delta", evento.text))
                        resposta = stream.get_final_message()
                    falhas_json = 0
                except ValueError:
                    # JSON de ferramenta impossível de interpretar: refaz a rodada (limitado).
                    falhas_json += 1
                    if falhas_json > 2:
                        raise
                    continue

                if resposta.stop_reason == "refusal":
                    self.events.put(("error", "O Claude recusou esta solicitação. Reformule a pergunta "
                                              "focando no diagnóstico técnico.", None))
                    return

                historico.append({"role": "assistant", "content": resposta.content})
                if resposta.stop_reason == "pause_turn":
                    continue

                chamadas = [bloco for bloco in resposta.content if bloco.type == "tool_use"]
                if not chamadas:
                    self.events.put(("success", historico))
                    return
                if resposta.stop_reason == "max_tokens":
                    raise RuntimeError("A resposta foi cortada antes de concluir a chamada da ferramenta.")

                resultados = []
                for chamada in chamadas:
                    self.events.put(("tool", ROTULOS.get(chamada.name, chamada.name) + "..."))
                    conteudo, erro = executar_ferramenta(chamada.name, chamada.input)
                    resultado = {"type": "tool_result", "tool_use_id": chamada.id, "content": conteudo}
                    if erro:
                        resultado["is_error"] = True
                    resultados.append(resultado)
                # Todos os resultados numa única mensagem de usuário.
                historico.append({"role": "user", "content": resultados})

            self.events.put(("error", "Limite de consultas por pergunta atingido. Divida a pergunta em partes.", None))
        except Exception as exc:  # noqa: BLE001 - mostrado ao usuário
            self.events.put(("error", _mensagem_erro(exc), None))

    # -------------------------------------------------- eventos da thread
    def _process_events(self) -> None:
        try:
            while True:
                evento = self.events.get_nowait()
                tipo = evento[0]
                if tipo == "delta":
                    if not self._resposta_iniciada:
                        self._inserir("CLAUDE\n", "assistant")
                        self._resposta_iniciada = True
                    self._inserir(evento[1], "body")
                elif tipo == "tool":
                    if self._resposta_iniciada:
                        self._inserir("\n", "body")
                        self._resposta_iniciada = False
                    self._inserir(f"⚙ {evento[1]}\n", "tool")
                elif tipo == "sdk":
                    if "erro" in _sdk:
                        self._append("SISTEMA", f"Não foi possível carregar o Claude: {_sdk['erro']}")
                    else:
                        self._append("SISTEMA", "Claude pronto.")
                elif tipo == "success":
                    self.messages = evento[1]
                    self._inserir("\n\n", "body")
                    self._resposta_iniciada = False
                    self._set_busy(False)
                elif tipo == "error":
                    if self._resposta_iniciada:
                        self._inserir("\n\n", "body")
                        self._resposta_iniciada = False
                    self._append("SISTEMA", f"Falha: {evento[1]}\nA pergunta voltou para o campo; "
                                            "pressione Enter para tentar de novo.")
                    self._set_busy(False)
                    self.entry.delete(0, "end")
                    self.entry.insert(0, self.pending_prompt)
        except queue.Empty:
            pass
        if self.window.winfo_exists():
            self.window.after(80, self._process_events)


_janela_aberta: AssistenteIAWindow | None = None


def abrir_assistente(parent: tk.Misc) -> None:
    """Abre o assistente ou traz para frente a janela já aberta (mantém a conversa)."""
    global _janela_aberta
    if not _sdk_pronta.is_set() and not getattr(abrir_assistente, "_carregando", False):
        abrir_assistente._carregando = True
        threading.Thread(target=_carregar_sdk, daemon=True).start()
    if _janela_aberta is not None and _janela_aberta.window.winfo_exists():
        _janela_aberta.window.deiconify()
        _janela_aberta.window.lift()
        _janela_aberta.window.focus_force()
        return
    _janela_aberta = AssistenteIAWindow(parent)
