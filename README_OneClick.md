# OneClick 1.2.2 — Assistente IA com Claude + DigisatWeb

## Novidades da 1.2.2 — Consulta de cidades NFS-e
- **Emissor Nacional / Cidades Homologadas encontram a cidade em qualquer formato**: "Caxias do Sul - RS", "Caxias do Sul/RS", "Caxias do Sul, RS", com ou sem acento, ou pelo código IBGE. Antes, hífen, barra ou vírgula davam "não homologada".
- Quando o nome é parcial, **lista todas as cidades encontradas** (ex.: "Porto Alegre" mostra RS, MT, PI e TO, com a de nome exato primeiro). Antes, só aparecia a primeira cidade do arquivo, muitas vezes a errada.
- "Aproveitamento de Créditos" volta a aparecer (o arquivo grava a tag como `AproveitametoDeCreditos`); também mostra Produção e Padrão Contribuinte RFB. Valores exibidos como Sim/Não.

## Novidades da 1.2.1
- Novo `Oneclick.exe` (PyInstaller, arquivo único), sem a dependência PyQt5.
- No executável, o `.env` é lido da **mesma pasta do `Oneclick.exe`** (antes procuraria na pasta temporária do PyInstaller).
- Para usar o executável: copie `Oneclick.exe` e um `.env` preenchido (modelo em `.env.example`) para a mesma pasta. O `.env` nunca vai para o Git.

Esta atualização modifica exclusivamente o projeto OneClick. O Jason não é utilizado.

## Incluído
- Assistente IA com **Claude** (Anthropic, modelo `claude-opus-5-5`), com respostas em streaming e ferramentas somente leitura.
- Ferramenta para consultar metadados no MongoDB local do SuiteG6 (CF-e, NFC-e, NF-e Saída e NF-e Entrada; até 90 dias e 5.000 documentos por consulta; até 10 amostras).
- Ferramentas do **DigisatWeb**: status do servidor, diagnóstico do Gerenciador/Desktop e resumo dos XMLs locais.
- XML, CNPJ, CPF, chaves de acesso, IDs e tokens não são enviados à IA (são omitidos ou mascarados).
- A rotina existente Buscar XML lê a conexão MongoDB do `.env`.

## Novidades da 1.2.0 — Assistente com Claude e DigisatWeb
### Claude
- OpenAI substituída pela SDK oficial da Anthropic (`anthropic`). Modelo e esforço de raciocínio configuráveis no `.env` (`CLAUDE_MODEL`, `CLAUDE_EFFORT`).
- O texto aparece enquanto é gerado; cada consulta a ferramenta aparece no chat (⚙).
- Se o modelo recusar uma pergunta por política, a API tenta automaticamente um modelo alternativo (*server-side fallback*, beta).
- Atalhos: Status DigisatWeb, Diagnóstico Gerenciador, XMLs do mês, NFC-e no mês.
- A biblioteca é carregada em segundo plano ao abrir o assistente (na unidade de rede o primeiro carregamento pode levar alguns minutos).

### Conexão com o DigisatWeb (somente leitura)
O DigisatWeb não tem API pública de consulta: as rotas `/api/v1/*_manager` são exclusivas do Gerenciador (token protegido) e o banco local do Desktop (`database.sqlite`) é criptografado. O assistente usa apenas fontes seguras, sem credenciais:
- **`status_servidor_digisatweb`**: acessa a página inicial (`DIGISATWEB_URL`) e informa se está online, a latência, a versão e se a tela de login carrega. Detecta *502 Bad Gateway* e servidor inacessível.
- **`diagnostico_gerenciador_digisatweb`**: verifica se o Gerenciador e o Desktop estão instalados e rodando; mostra a configuração de impressora/balança/SAT sem dados sensíveis; checa vínculo de empresa/usuário, token, certificado e assinatura do SAT; agrupa os erros mais frequentes dos logs (1 a 30 dias).
- **`resumo_dfe_digisatweb`**: conta os XMLs guardados pelo Desktop em `DFe\` por emitente (4 últimos dígitos do CNPJ), tipo, mês e situação (Concluído, Rejeitado, Aguardando, Cancelado), com valor total.

## Novidades da 1.1.7
### Visual
- Novo layout em cartões: Consulta de cidades NFS-e, Busca e exportação de XML, Ferramentas do sistema e Resultados.
- Logo DigiSat integrada ao degradê (sem o retângulo de fundo), com proporção preservada; textos de cabeçalho e rodapé suavizados.
- Botões padronizados: azul = ação principal, azul-escuro = ação comum, âmbar = ação que altera o sistema (Reparar Mongo, Parar Serviços, Conceder Permissões). Efeito hover e cursor de clique.
- Tela de login redesenhada; janelas abrem centralizadas. Botão "Limpar" no painel de resultados.

### Geral
- Operações demoradas (Buscar XML, Backup, Permissões, Serviços, Reparo, API Prefeituras) rodam em segundo plano: a janela não congela mais.
- O app abre mesmo sem acesso à rede `\\192.168.0.250` (logo/ícone viram texto em vez de travar a inicialização).
- Gradiente de fundo corrigido (era cinza por um bug; agora usa o azul definido no código).
- Painel de resultados com barra de rolagem. Dependência PyQt5 (não utilizada) removida.

### Login
- Enter funciona nos campos; a senha do minuto anterior também é aceita (evita falha na virada do minuto).

### Buscar / Exportar XML
- Datas obrigatórias e validadas (aceita `AAAA-MM-DD` ou `DD/MM/AAAA`), preenchidas com o mês atual. Antes, data vazia ou inválida buscava a coleção inteira.
- O filtro de tipo/XML é feito no MongoDB e só os campos necessários são lidos.
- Exportação em subpasta por busca (`Movimentacoes\<tipo>_<início>_a_<fim>`), com resumo final, uma mensagem só para erros e abertura da pasta no Explorer.
- Documentos sem chave de acesso não se sobrescrevem mais (`Movimentacoes.xml`); "Cancelada"/"Cancelado" vão para `Cancelado`.

### Cidades NFS-e
- Campos ausentes no XML não interrompem mais a busca; mostra o nome da cidade encontrada e avisa se o arquivo não existir.

### Ferramentas de sistema
- Confirmação antes de Permissões, Parar Serviços e Reparar Mongo.
- Sem privilégio de administrador, os comandos abrem num prompt elevado (UAC) que fica aberto para conferir o resultado; com privilégio, o resultado aparece no painel.
- Permissões usam `icacls` com o SID do grupo Todos (`*S-1-1-0`), funcionando em Windows de qualquer idioma; pastas inexistentes são ignoradas e a mensagem aparece uma única vez.
- `net stop` de serviço já parado não conta como falha.
- Backup em pasta com data/hora (`D:\DadosBkp\Dados_AAAAMMDD_HHMMSS`), sem sobrescrever backups anteriores; avisa se o MongoDB estiver rodando e pede outra pasta se a unidade D: não existir.

### API Prefeituras
- Problemas aparecem primeiro, com resumo (total / com problema / horário).

### Assistente IA
- O modelo recebe a data de hoje (antes não sabia resolver "este mês", "últimos 7 dias").
- Uma falha no meio da conversa não corrompe mais o histórico; a pergunta volta para o campo para tentar de novo.
- Botão "Nova conversa"; reabrir o assistente traz a janela existente para frente.
- A consulta devolve o total por situação; filtro de NF-e/NFC-e corrigido (documentos com algum histórico sem XML eram descartados).

## Instalação
1. Faça backup da pasta atual do OneClick.
2. Extraia o conteúdo desta pasta sobre uma cópia do projeto atual.
3. Execute `python -m pip install -r requirements.txt`.
4. Copie `.env.example` para `.env`, ao lado de `Oneclick.py`.
5. Credencial do Claude: faça login pelo navegador com `ant auth login` (conta do Claude Console; não precisa criar chave) **ou** preencha `ANTHROPIC_API_KEY` no `.env`.
6. Preencha `MONGODB_URI` com os dados locais corretos. As variáveis `DIGISATWEB_*` são opcionais.
7. Execute `python Oneclick.py`.

A URI de exemplo usa valores fictícios. Use uma conta MongoDB de leitura. Não compartilhe o `.env`. A chave OpenAI antiga não é mais usada: remova `OPENAI_API_KEY` do `.env` e revogue a chave.

## Testes
- Abra o OneClick e confirme as funções antigas.
- Solicite ao assistente a contagem de NFC-e em um período de até 90 dias.
- Teste os quatro tipos de documentos, datas inválidas e período acima de 90 dias.
- Teste Buscar XML após configurar `MONGODB_URI`.
- Use os atalhos do assistente: Status DigisatWeb, Diagnóstico Gerenciador e XMLs do mês.

## Limitações
- Somente leitura de metadados; sem emissão, cancelamento, escrita ou exportação pelo assistente.
- DigisatWeb: sem login na conta do cliente; dados de vendas do DigisatWeb vêm só dos XMLs locais do Desktop. O motivo das rejeições não fica nos XMLs locais.
- Consultas diretas à base do DigisatWeb dependem de uma API de consulta oficial ou de um acesso somente leitura fornecido pela equipe do DigisatWeb.
- O total pode ser parcial se o limite de 5.000 documentos analisados for atingido.
- A validação de conexão real depende do MongoDB e da chave configurados no computador de destino.
