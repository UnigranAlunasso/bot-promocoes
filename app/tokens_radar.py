"""Provedor privado explícito. Import/construção não leem arquivo nem ambiente.

Reutiliza a transação OAuth existente, sem GET de validação, sem retry, sem
exportar tokens ao ambiente. O chamador continua responsável pelo bloqueio do
radar: renovação nunca reconcilia uma coleta nem libera uma negativa de acesso.
"""
import math
import re
import time

from credenciais_oauth import (ArmazenamentoOAuth, CHAVES, PREFIXO, ErroOAuth,
    conferir_estado, trocar_bloqueado, validar_cliente, token_valido)


class ProvedorTokenRadar:
    def __init__(self, caminho, *, renovacao_automatica_autorizada=False,
                 margem_segundos=120, transporte=None, agora=time.time,
                 espera_bloqueio=5, limite_segundos=30):
        if (type(renovacao_automatica_autorizada) is not bool
                or type(margem_segundos) is not int or not 90 <= margem_segundos <= 3600
                or type(espera_bloqueio) not in (int,float) or not 0 <= espera_bloqueio <= 30
                or type(limite_segundos) not in (int,float) or not 0 < limite_segundos <= 60
                or not callable(agora)):
            raise ErroOAuth("configuracao_provedor_radar_invalida")
        self._arquivo = ArmazenamentoOAuth(caminho)  # Sem default .env e sem I/O.
        self._autorizada = renovacao_automatica_autorizada
        self._margem, self._transporte, self._agora = margem_segundos, transporte, agora
        self._espera, self._limite = espera_bloqueio, limite_segundos

    def _validade(self, snapshot):
        valor = snapshot.valores.get(CHAVES[2])
        if not isinstance(valor,str) or not re.fullmatch(r"[0-9]{1,13}",valor):
            raise ErroOAuth("expiracao_radar_nao_confirmada")
        agora = self._agora()
        if type(agora) not in (int,float) or not math.isfinite(agora) or not 0 <= agora < 10**12:
            raise ErroOAuth("relogio_oauth_radar_invalido")
        return int(valor) - agora

    @staticmethod
    def _token(snapshot):
        token = snapshot.valores.get(CHAVES[0])
        # Mesmo contrato do worker homologado; não relaxar validação da coleta.
        if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9._-]{8,8192}",token):
            raise ErroOAuth("token_radar_formato_invalido")
        return token

    def _ler_geracao_confirmada(self):
        snapshot = self._arquivo.ler()
        estado = self._arquivo.ler_estado()
        conferir_estado(self._arquivo, snapshot, estado)
        # A leitura inicial sem journal existe para o provisionamento supervisionado.
        # O radar só consome uma geração confirmada, ainda não usada na rotação.
        if (estado["estado"] != "concluido"
                or estado["refresh_atual"] in estado["refresh_utilizados"]
                or not token_valido(snapshot.valores.get(CHAVES[1]))):
            raise ErroOAuth("estado_oauth_radar_nao_confirmado")
        return snapshot, estado

    def __call__(self, *, permitir_renovacao=False):
        if type(permitir_renovacao) is not bool:
            raise ErroOAuth("configuracao_provedor_radar_invalida")
        try:
            fim = time.monotonic() + self._limite
            with self._arquivo.bloquear(self._espera):
                # Reler depois do lock: outra instância pode já ter renovado.
                snapshot, estado = self._ler_geracao_confirmada()
                restante = self._validade(snapshot)
                if restante <= self._margem:
                    if not (self._autorizada and permitir_renovacao):
                        raise ErroOAuth("renovacao_radar_nao_autorizada")
                    validar_cliente(snapshot)
                    dados = dict(grant_type="refresh_token", client_id=snapshot.valores[PREFIXO+"CLIENT_ID"],
                        client_secret=snapshot.valores[PREFIXO+"CLIENT_SECRET"], refresh_token=snapshot.valores[CHAVES[1]])
                    trocar_bloqueado(self._arquivo,snapshot,estado,dados,tipo="refresh",
                        transporte=self._transporte,agora=self._agora,fim=fim,sincronizar=False)
                    # Retornar só após reler configuração e journal confirmados.
                    snapshot, _ = self._ler_geracao_confirmada()
                    if self._validade(snapshot) <= self._margem:
                        raise ErroOAuth("validade_token_radar_insuficiente")
                return self._token(snapshot)
        except ErroOAuth:
            raise
        except (Exception,KeyboardInterrupt):
            raise ErroOAuth("provedor_oauth_radar_nao_confirmado") from None
