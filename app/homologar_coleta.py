"""Entrada explícita do perfil; import não executa radar nem lê configuração.

A CLI supervisiona somente seu worker isolado para encerrar também DNS/I/O
travados em 60 segundos. O worker não pode criar processos ou abrir bancos.
"""
import argparse
import contextlib
import getpass
import hmac
import importlib
import io
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
import warnings

from contagem_coleta import validar_contagem
from telemetria_http import ciclo_valido, telemetria_indisponivel, validar_telemetria

_MAX_JSON_WORKER_BYTES = 65536


def executar_homologacao(termo, token, *, max_produtos=1, max_ofertas=3,
                         transporte=None, relogio=None, verificar_evidencias=False, evidencias_publicas=False,
                         modalidade="ranking", categoria_id=None, usar_tendencias=True, produtos_recentes=(), revisita=None):
    """Núcleo isolado, com injeção de transporte/relógio para testes offline.

    Para rede real, usar exclusivamente a CLI supervisionada abaixo.
    """
    from perfil_coleta import PerfilColeta, InterromperColeta, ViolacaoColeta
    opcoes = dict(max_produtos=max_produtos, max_ofertas=max_ofertas, transporte=transporte,
                  verificar_evidencias=verificar_evidencias, evidencias_publicas=evidencias_publicas,
                  modalidade=modalidade, categoria_id=categoria_id, usar_tendencias=usar_tendencias,
                  produtos_recentes=produtos_recentes, revisita=revisita)
    if relogio is not None: opcoes["relogio"] = relogio
    perfil = PerfilColeta(termo, token, **opcoes)
    try:
        with perfil, contextlib.redirect_stdout(io.StringIO()):
            perfil.etapa = "importacao_radar"
            radar = importlib.import_module("radar_mercadolivrre")
            perfil.etapa = "execucao_radar"
            if modalidade == "ranking":
                radar.executar_radar(homologacao=perfil)
            else:
                from modalidades_radar import coletar_modalidade
                coletar_modalidade(perfil)
            if verificar_evidencias or evidencias_publicas:
                perfil.coletar_evidencias()
            perfil.restante()
    except (InterromperColeta, ViolacaoColeta):
        pass
    except KeyboardInterrupt:
        perfil.motivo = "interrompida_pelo_operador"
    except Exception:
        perfil.motivo = perfil.motivo or ("inicializacao_perfil_falhou"
            if perfil.etapa == "inicializacao_perfil" else "coleta_falha_interna")
    return perfil.resumo()


def _falha(motivo, *, etapa="supervisao_worker", duracao=None):
    return dict(perfil="homologacao_coleta", sucesso=False, estado="interrompida",
                motivo=motivo, etapa=etapa, http_status=None, endpoint=None, erro_provedor=None,
                requisicoes=None, telemetria=telemetria_indisponivel(), duracao_segundos=duracao, ofertas=[],
                persistencia=False, publicacao=False, ia=False, carryover=False)


def _encerrar_worker(processo):
    try:
        processo.kill()
    except Exception:
        pass  # Pode ter terminado entre a falha e kill(). Confirmar abaixo.
    try:
        processo.communicate(timeout=5)
        return type(processo.returncode) is int
    except Exception:
        return False


def _pares_sem_duplicatas(pares):
    campos = dict(pares)
    if len(campos) != len(pares):
        raise ValueError()
    return campos


def _supervisionar(args, token, *, criar_processo=None):
    inicio = time.monotonic()
    ciclo_id = getattr(args, "ciclo_id", None)
    def falhar(motivo, etapa="comunicacao_worker"):
        falha = _falha(motivo, etapa=etapa, duracao=round(max(0, time.monotonic() - inicio), 3))
        if ciclo_valido(ciclo_id):
            falha["telemetria"] = telemetria_indisponivel(ciclo_id)
        return falha
    # Nenhum token em argv, arquivo ou ambiente do filho. Só pipe anônimo.
    try:
        nonce = secrets.token_hex(32)
        ambiente = {k: v for k, v in os.environ.items() if k.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP"}}
        ambiente.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHON_DOTENV_DISABLED="1",
                        BOT_HOMOLOG_NONCE=nonce)
        comando = [sys.executable, "-X", "utf8", "-B", str(Path(__file__).resolve()),
                   "--homologacao", "--worker-isolado", "--termo", args.termo,
                   "--max-produtos", str(args.max_produtos), "--max-ofertas", str(args.max_ofertas)]
        if getattr(args, "verificar_evidencias", False): comando.append("--verificar-evidencias")
        if getattr(args, "evidencias_publicas", False): comando.append("--evidencias-publicas")
        if getattr(args, "modalidade", "ranking") != "ranking":
            comando.extend(["--modalidade", args.modalidade])
        if getattr(args, "categoria", None): comando.extend(["--categoria", args.categoria])
        if getattr(args, "sem_tendencias", False): comando.append("--sem-tendencias")
        for produto in getattr(args,"ignorar_produto", ()):
            comando.extend(["--ignorar-produto",produto])
        if getattr(args,"revisita",None) is not None:
            comando.extend(["--revisitar",json.dumps(args.revisita,allow_nan=False)])
        opcoes = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                      text=True, encoding="utf-8", env=ambiente, shell=False)
        if os.name == "nt": opcoes["creationflags"] = subprocess.CREATE_NO_WINDOW
        entrada = dict(nonce=nonce, token=token)
        if ciclo_id is not None:
            if not ciclo_valido(ciclo_id):
                return falhar("supervisor_configuracao_falhou", "supervisao_worker")
            entrada["ciclo_id"] = ciclo_id
        pacote = json.dumps(entrada)
        processo = (criar_processo or subprocess.Popen)(comando, **opcoes)
    except OSError:
        return falhar("supervisor_indisponivel", "supervisao_worker")
    except Exception:
        return falhar("supervisor_configuracao_falhou", "supervisao_worker")
    try:
        saida, _ = processo.communicate(pacote, timeout=60)
    except subprocess.TimeoutExpired:
        encerrado = _encerrar_worker(processo)
        return falhar("prazo_global_excedido" if encerrado else "worker_encerramento_nao_confirmado", "supervisao_worker")
    except KeyboardInterrupt:
        encerrado = _encerrar_worker(processo)
        return falhar("interrompida_pelo_operador" if encerrado else "worker_encerramento_nao_confirmado", "supervisao_worker")
    except Exception:
        encerrado = _encerrar_worker(processo)
        return falhar("worker_comunicacao_falhou" if encerrado else "worker_encerramento_nao_confirmado")
    if (type(processo.returncode) is not int or processo.returncode not in (0, 2)
            or not isinstance(saida, str) or len(saida) > _MAX_JSON_WORKER_BYTES):
        return falhar("worker_nao_confirmou_resultado")
    try:
        if len(saida.encode("utf-8")) > _MAX_JSON_WORKER_BYTES:
            raise ValueError()
        resultado = json.loads(saida, object_pairs_hook=_pares_sem_duplicatas)
        if not isinstance(resultado, dict) or resultado.get("perfil") != "homologacao_coleta":
            raise ValueError()
        sucesso = resultado.get("sucesso")
        if type(sucesso) is not bool or sucesso != (processo.returncode == 0):
            raise ValueError()
        status = resultado.get("http_status")
        telemetria = resultado.get("telemetria")
        if ("requisicoes" in resultado and "http_status" in resultado
                and (status is None or type(status) is int)
                and validar_telemetria(telemetria, resultado["requisicoes"], ciclo_id=ciclo_id)):
            eventos = telemetria["eventos"]
            ultimo_status = eventos[-1]["http_status"] if eventos else None
            if (status == ultimo_status and (not sucesso or (telemetria["estado"] == "COMPLETA"
                    and all(e["resultado"] == "CORPO_PROCESSADO" for e in eventos)))
                    and token not in json.dumps(resultado, allow_nan=False)):
                if "contagem_coleta" in resultado and not validar_contagem(resultado["contagem_coleta"]):
                    del resultado["contagem_coleta"]
                return resultado
    except (ValueError, TypeError, RecursionError):
        return falhar("worker_nao_confirmou_resultado")
    falha = falhar("worker_nao_confirmou_resultado")
    # O diagnóstico de acesso já recebido pertence ao resultado da coleta.
    # Aproveitar somente o status validado, sem copiar o envelope ou ofertas.
    if not sucesso and type(status) is int and 400 <= status <= 499:
        falha.update(http_status=status, motivo=f"http_{status}")
    return falha


def main(argv=None):
    from perfil_coleta import ConfiguracaoColetaInvalida, PerfilColeta, carregar_objeto_restrito
    parser = argparse.ArgumentParser(description="Coleta limitada Mercado Livre, sem persistência ou publicação.")
    parser.add_argument("--homologacao", action="store_true", required=True)
    parser.add_argument("--termo", required=True)
    parser.add_argument("--modalidade", choices=("ranking", "especifica", "automatico"), default="ranking")
    parser.add_argument("--categoria", help="ID público oficial, obrigatório no radar automático")
    parser.add_argument("--sem-tendencias", action="store_true", help="Somente ranking; escolher antes de qualquer GET")
    parser.add_argument("--ignorar-produto", action="append", default=[], help="ID público recente; máximo 20 no modo automático")
    parser.add_argument("--revisitar", help="Identidade pública em JSON, reservada pelo radar; sem credenciais")
    parser.add_argument("--max-produtos", type=int, choices=range(1, 4), default=1)
    parser.add_argument("--max-ofertas", type=int, choices=range(1, 4), default=3)
    evidencias = parser.add_mutually_exclusive_group()
    evidencias.add_argument("--verificar-evidencias", action="store_true",
                           help="Consulta anúncios e vendedores do lote capturado, sob o mesmo orçamento.")
    evidencias.add_argument("--evidencias-publicas", action="store_true",
                           help="Consulta somente vendedores do lote; não consulta /items nem comprova estoque/variação.")
    parser.add_argument("--worker-isolado", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--diretorio-revisao", help="Importa o resultado no banco dedicado, somente após encerrar o worker")
    args = parser.parse_args(argv)
    args.revisita = None
    if args.revisitar is not None:
        args.revisita = carregar_objeto_restrito(args.revisitar,4096)
        if args.revisita is None:
            print(json.dumps(_falha("revisita_configuracao_invalida",etapa="configuracao_perfil")))
            return 2
    if args.worker_isolado:
        if args.diretorio_revisao:
            print(json.dumps(_falha("worker_persistencia_bloqueada", etapa="recepcao_worker")))
            return 2
        nonce = os.environ.pop("BOT_HOMOLOG_NONCE", "")
        if not nonce or sys.stdin.isatty():
            print(json.dumps(_falha("worker_sem_supervisor", etapa="recepcao_worker")))
            return 2
        if len(nonce) != 64 or any(c not in "0123456789abcdef" for c in nonce):
            print(json.dumps(_falha("worker_nonce_invalido", etapa="recepcao_worker")))
            return 2
        etapa_worker = "recepcao_worker"
        try:
            pacote = carregar_objeto_restrito(sys.stdin.read(16385), 16384)
            if (pacote is None or set(pacote) not in ({"nonce", "token"}, {"nonce", "token", "ciclo_id"})
                    or ("ciclo_id" in pacote and not ciclo_valido(pacote["ciclo_id"]))):
                resultado = _falha("worker_pacote_invalido", etapa="recepcao_worker")
            elif (not isinstance(pacote["nonce"], str) or not pacote["nonce"].isascii()
                    or not hmac.compare_digest(pacote["nonce"], nonce)):
                resultado = _falha("worker_nonce_invalido", etapa="recepcao_worker")
            else:
                etapa_worker = "execucao_worker"
                resultado = executar_homologacao(args.termo, pacote["token"],
                    max_produtos=args.max_produtos, max_ofertas=args.max_ofertas,
                    verificar_evidencias=args.verificar_evidencias, evidencias_publicas=args.evidencias_publicas,
                    modalidade=args.modalidade, categoria_id=args.categoria, usar_tendencias=not args.sem_tendencias,
                    produtos_recentes=args.ignorar_produto, revisita=args.revisita)
                if "ciclo_id" in pacote:
                    resultado["telemetria"]["ciclo_id"] = pacote["ciclo_id"]
        except ConfiguracaoColetaInvalida as erro:
            resultado = _falha(erro.codigo, etapa=erro.etapa)
        except Exception:
            resultado = _falha("worker_comunicacao_falhou" if etapa_worker == "recepcao_worker"
                               else "worker_execucao_falhou", etapa=etapa_worker)
    else:
        if not sys.stdin.isatty():
            print(json.dumps(_falha("token_exige_terminal_protegido", etapa="entrada_token")))
            return 2
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass("Token temporário do Mercado Livre (não será salvo): ")
        except EOFError:
            resultado = _falha("terminal_entrada_encerrada", etapa="entrada_token")
        except KeyboardInterrupt:
            resultado = _falha("interrompida_pelo_operador", etapa="entrada_token")
        except Exception:
            resultado = _falha("terminal_protegido_falhou", etapa="entrada_token")
        else:
            try:
                # Mesma validação anterior, antes de iniciar o worker.
                PerfilColeta(args.termo, token, max_produtos=args.max_produtos, max_ofertas=args.max_ofertas,
                             verificar_evidencias=args.verificar_evidencias, evidencias_publicas=args.evidencias_publicas,
                             modalidade=args.modalidade, categoria_id=args.categoria, usar_tendencias=not args.sem_tendencias,
                             produtos_recentes=args.ignorar_produto, revisita=args.revisita)
            except ConfiguracaoColetaInvalida as erro:
                resultado = _falha(erro.codigo, etapa=erro.etapa)
            except KeyboardInterrupt:
                resultado = _falha("interrompida_pelo_operador", etapa="configuracao_perfil")
            except Exception:
                resultado = _falha("perfil_configuracao_falhou", etapa="configuracao_perfil")
            else:
                try:
                    resultado = _supervisionar(args, token)
                except KeyboardInterrupt:
                    resultado = _falha("interrompida_pelo_operador", etapa="supervisao_worker")
    if not args.worker_isolado and args.diretorio_revisao and resultado.get("ofertas"):
        # O perfil/worker já encerrou. Só projeção pública da coleta, nunca
        # pacote de autenticação, prova comercial ou dados operacionais.
        try:
            from revisao_manual import FilaRevisaoPersistente
            importacao = FilaRevisaoPersistente(args.diretorio_revisao).adicionar_coleta(resultado, com_contagem=True)
            resultado.update(persistencia_revisao=True, candidatos_revisao=len(set(importacao["ids"])),
                             fichas_revisao=importacao["fichas"])
        except Exception:
            resultado.update(persistencia_revisao=False, diagnostico_revisao="importacao_revisao_nao_confirmada")
    print(json.dumps(resultado, ensure_ascii=False, allow_nan=False))
    return 0 if resultado["sucesso"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
