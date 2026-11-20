# Backup verificável do radar — procedimento preparado, não executado

Exige autorização separada para ler o banco real e escrever o backup privado.
Não executar durante coleta, migração ou reconciliação. Parar o agendamento e
encerrar normalmente todas as instâncias antes. Não encerrar processos à força
nem apagar WAL/SHM/journals para liberar o banco.

O procedimento abaixo usa somente a API SQLite de backup. Não chama `abrir_radar`,
`status`, coletor ou fila: esses pontos de entrada poderiam migrar o banco.
Preserva inclusive metadados inválidos para permitir recuperação; verificar um
backup não equivale a aprovar o conteúdo para operação. Não inclui `.env`, OAuth,
sessões ou o banco de revisão. O diretório privado fica fora do projeto/Git.

## PowerShell — somente para futura execução autorizada no PC 1

O script não sobrescreve arquivos. Em falha, mantém o diretório parcial para
inspeção, mas **não** o considera backup válido sem `manifesto.json` e a mensagem
`backup_verificado`. Usa leitura SQLite `mode=ro`, sem fallback para escrita na
origem. Se houver hot journal exigindo recuperação, abortar e planejar uma
recuperação separada; não mudar o modo nem apagar arquivos automaticamente.

```powershell
$ErrorActionPreference = 'Stop'
$Projeto = 'C:\Users\hugok\Downloads\BOT PROMOÇÕES'
$Origem = Join-Path $Projeto 'radar_autonomo'
$Backup = Join-Path $env:USERPROFILE ('Downloads\BackupRadar-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
$Python = Join-Path $Projeto '.venv\Scripts\python.exe'
New-Item -ItemType Directory -Path $Backup -ErrorAction Stop | Out-Null
$SidAtual = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
& icacls.exe $Backup /inheritance:r /grant:r ('*{0}:(OI)(CI)F' -f $SidAtual) | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Permissões privadas não confirmadas; não iniciar backup.' }
$Codigo = @'
import hashlib, json, os, sqlite3, sys, time
from contextlib import closing
from pathlib import Path
from datetime import datetime, timezone

def executar():
    projeto, raiz, destino = map(Path, sys.argv[1:4])
    sys.path.insert(0, str(projeto / 'app'))
    from radar_autonomo import _APP, _MARCA, _objetos_esperados
    from persistencia_revisao import _arquivo_regular
    raiz = raiz.absolute()
    if raiz.name != 'radar_autonomo': raise ValueError()
    for p in (raiz, *raiz.parents):
        if p.is_symlink() or p.is_junction(): raise ValueError()
    banco, marca = raiz / 'radar.sqlite3', raiz / '.radar-v1'
    for p in (banco, marca): _arquivo_regular(p)
    for sufixo in ('-wal', '-shm', '-journal'):
        _arquivo_regular(Path(str(banco) + sufixo), ausente=True)
    if marca.stat().st_size != len(_MARCA) or marca.read_bytes() != _MARCA: raise ValueError()
    alvo = destino / 'radar.sqlite3'
    for p in (alvo, destino / '.radar-v1', destino / 'manifesto.json'):
        if p.exists(): raise ValueError()
    inicio = time.monotonic()
    def progresso(*args):
        if time.monotonic() - inicio > 60: raise TimeoutError()
    def resumo(con, tabelas):
        resultado = {}
        for tabela in tabelas:  # Nomes da whitelist de esquema, nunca do usuário.
            h, n = hashlib.sha256(), 0
            for linha in con.execute('SELECT * FROM ' + tabela + ' ORDER BY 1'):
                h.update(json.dumps(linha, ensure_ascii=True, allow_nan=False,
                    separators=(',', ':')).encode('utf-8') + b'\n')
                n += 1
            resultado[tabela] = {'registros': n, 'sha256_logico': h.hexdigest()}
        return resultado
    with closing(sqlite3.connect(banco.as_uri() + '?mode=ro', uri=True, timeout=5)) as origem:
        origem.execute('BEGIN DEFERRED')
        versao = origem.execute('PRAGMA user_version').fetchone()[0]
        app = origem.execute('PRAGMA application_id').fetchone()[0]
        objetos = origem.execute("SELECT name,type,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name").fetchall()
        if versao not in (1, 2, 3) or app != _APP or objetos != _objetos_esperados(versao): raise ValueError()
        tabelas = [nome for nome, tipo, sql in objetos if tipo == 'table']
        antes = resumo(origem, tabelas)
        with os.fdopen(os.open(alvo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb'): pass
        with closing(sqlite3.connect(alvo.as_uri() + '?mode=rw', uri=True, timeout=5)) as copia:
            origem.backup(copia, pages=128, progress=progresso, sleep=0.1)
        origem.rollback()
    with closing(sqlite3.connect(alvo.as_uri() + '?mode=ro', uri=True, timeout=5)) as copia:
        copiados = copia.execute("SELECT name,type,sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*' ORDER BY name").fetchall()
        if copiados != objetos or copia.execute('PRAGMA user_version').fetchone()[0] != versao: raise ValueError()
        if copia.execute('PRAGMA application_id').fetchone()[0] != app: raise ValueError()
        # Somente após reconhecer o esquema exato, sem expressões desconhecidas.
        if copia.execute('PRAGMA integrity_check').fetchall() != [('ok',)]: raise ValueError()
        if resumo(copia, tabelas) != antes: raise ValueError()
    with (destino / '.radar-v1').open('xb') as arq:
        arq.write(_MARCA); arq.flush(); os.fsync(arq.fileno())
    def sha256(arquivo):
        with arquivo.open('rb') as arq: return hashlib.file_digest(arq, 'sha256').hexdigest()
    manifesto = dict(verificado=True, criado_em=datetime.now(timezone.utc).isoformat(),
        versao=versao, application_id=app, tabelas=antes,
        arquivos={p.name: dict(bytes=p.stat().st_size, sha256=sha256(p))
            for p in (alvo, destino / '.radar-v1')})
    with (destino / 'manifesto.json').open('x', encoding='utf-8') as arq:
        json.dump(manifesto, arq, ensure_ascii=True, indent=2)
        arq.flush(); os.fsync(arq.fileno())
    print('backup_verificado')  # Sem linhas do banco, URLs, tokens ou exceções livres.

try:
    executar()
except Exception:
    print('backup_nao_confirmado; preserve a origem e confira a copia privadamente', file=sys.stderr)
    sys.exit(2)
'@
$Codigo | & $Python -X utf8 -B - $Projeto $Origem $Backup
if ($LASTEXITCODE -ne 0) { throw 'Backup não confirmado. Não migrar nem restaurar usando esta cópia.' }
Write-Host ('Backup privado verificado em: ' + $Backup)
```

O prazo do callback cobre a transferência; não é um watchdog físico para disco
ou sistema operacional travado. A operação deve ser supervisionada. O manifesto
contém hashes/contagens, não cópia textual dos registros. Guardá-lo privadamente.
Este bloco foi preparado e conferido sintaticamente, mas **não executado**.
A API de backup e a preservação de WAL foram testadas somente em fixtures.

## Restauração

1. Obter autorização própria; parar todas as instâncias. Preservar o diretório
   original completo, inclusive sidecars existentes, sem sobrescrever ou apagar.
2. Recalcular os SHA-256 do backup e conferir tamanhos e manifesto. Trabalhar
   com uma cópia, mantendo o backup verificado intacto.
3. Restaurar `radar.sqlite3` e `.radar-v1` juntos em um diretório **novo e vazio**
   chamado `radar_autonomo`. Não misturar WAL/SHM antigos com o arquivo restaurado.
4. Validar em leitura a identificação, versão, esquema, integridade e os resumos
   lógicos do manifesto antes de apontar o aplicativo para o diretório novo.
   Não usar `status` como pré-verificação: ele pode disparar migração.
5. Conferir cursor, horário, bloqueios, intenção e pacote pendente sem os limpar.
   Abrir v1/v2 no código atual migrará para v3; isso exige decisão explícita.
   Não falsificar `user_version` para simular downgrade. Só autorizar o uso e a
   retomada depois de validar a restauração e reconciliar pendências reais.
