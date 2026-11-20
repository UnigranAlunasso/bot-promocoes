"""Invariantes offline do callback: só HTML/config públicos locais, sem browser."""
import base64
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unittest


RAIZ = Path(__file__).resolve().parents[1]


class Pagina(HTMLParser):
    def __init__(self, texto):
        super().__init__(convert_charrefs=True)
        self.tags=[]
        self.estilos=[]
        self._em_estilo=False
        self.feed(texto)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag,attrs))
        if tag=='style':
            self._em_estilo=True
            self.estilos.append('')

    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        self.handle_endtag(tag)

    def handle_endtag(self,tag):
        if tag=='style': self._em_estilo=False

    def handle_data(self,data):
        if self._em_estilo: self.estilos[-1]+=data


class CallbackOAuthTest(unittest.TestCase):
    def setUp(self):
        # Caminhos explícitos de código; não importa aplicação, não lê .env.
        self.html=(RAIZ/'public'/'index.html').read_text(encoding='utf-8')
        self.p=Pagina(self.html)
        self.hosting=json.loads((RAIZ/'firebase.json').read_text(encoding='utf-8'))['hosting']

    def headers(self):
        regras=self.hosting['headers']
        self.assertEqual(len(regras),1)
        self.assertEqual(regras[0]['source'],'**')
        pares=regras[0]['headers']
        self.assertEqual(len({p['key'].lower() for p in pares}),len(pares))
        return {p['key'].lower():p['value'] for p in pares}

    def test_pagina_em_portugues_e_identificada_sem_falso_sucesso_oauth(self):
        self.assertIn(('html',[('lang','pt-BR')]),self.p.tags)
        self.assertIn('Achadinhos Club',self.html)
        self.assertIn('não confirma',self.html)
        self.assertIn('prompt mascarado',self.html)
        self.assertIn('mesma execução',self.html)

    def test_somente_elementos_estaticos_sem_scripts_formularios_ou_recursos(self):
        permitidos={'html','head','meta','title','style','body','main','p','h1','ol','li','aside','strong','footer'}
        self.assertFalse({t for t,_ in self.p.tags}-permitidos)
        self.assertEqual([t for t,_ in self.p.tags].count('main'),1)

    def test_atributos_nao_carregam_recursos_nem_executam_eventos(self):
        permitidos={'lang','charset','name','content','class','id','aria-labelledby','role'}
        for tag,attrs in self.p.tags:
            for chave,valor in attrs:
                self.assertIn(chave,permitidos,(tag,chave))
                self.assertNotRegex(valor or '',r'(?i)(https?:|javascript:|data:|//)')

    def test_sem_sdks_rastreio_armazenamento_ou_rede(self):
        for proibido in ('<script','firebase','analytics','localstorage','sessionstorage',
                'indexeddb','document.cookie','navigator.','fetch(','xmlhttprequest',
                'websocket','serviceworker','caches.','<iframe','<form','<a '):
            self.assertNotIn(proibido,self.html.lower())

    def test_css_sem_fontes_imagens_importacoes_ou_enderecos(self):
        self.assertEqual(len(self.p.estilos),1)
        css=self.p.estilos[0]
        self.assertNotRegex(css,r'(?i)(url\s*\(|@import|@font-face|https?:|//)')
        self.assertNotIn('\\',css)  # Evita funções/endereço disfarçados por escape CSS.
        self.assertTrue(css.strip())

    def test_layout_responsivo_sem_dependencias(self):
        metas=[dict(a) for t,a in self.p.tags if t=='meta']
        self.assertIn({'name':'viewport','content':'width=device-width, initial-scale=1'},metas)
        self.assertIn('max-width:',self.p.estilos[0])
        self.assertIn('@media',self.p.estilos[0])

    def test_nao_ha_mecanismo_de_redirecionamento_ou_limpeza_da_url(self):
        self.assertFalse(self.hosting.get('redirects'))
        self.assertEqual(self.hosting['rewrites'],[{'source':'**','destination':'/index.html'}])
        self.assertNotRegex(self.html,r'(?i)(http-equiv|window\.location|replaceState|pushState)')
        self.assertFalse({'location','refresh'} & set(self.headers()))

    def test_csp_bloqueia_execucao_e_exfiltracao_e_nao_reporta_urls(self):
        csp=self.headers()['content-security-policy']
        segmentos=[s.strip().split() for s in csp.split(';') if s.strip()]
        self.assertEqual(len({s[0] for s in segmentos}),len(segmentos))
        diretivas={s[0]:s[1:] for s in segmentos}
        for nome in ('default-src','script-src','connect-src','img-src','font-src',
                'object-src','frame-src','frame-ancestors','base-uri','form-action','worker-src','media-src','manifest-src'):
            self.assertEqual(diretivas[nome],["'none'"])
        self.assertNotRegex(csp,r"(?i)(https?:|unsafe-|report-uri|report-to|\*)")

    def test_csp_autoriza_somente_o_hash_do_css_local(self):
        csp=self.headers()['content-security-policy']
        hash_css=base64.b64encode(hashlib.sha256(self.p.estilos[0].encode('utf-8')).digest()).decode('ascii')
        diretivas={s.split()[0]:s.split()[1:] for s in csp.split(';') if s.strip()}
        self.assertEqual(diretivas['style-src'],[f"'sha256-{hash_css}'"])
        self.assertEqual(diretivas['style-src-attr'],["'none'"])

    def test_headers_privacidade_cache_mime_e_enquadramento(self):
        h=self.headers()
        for chave,valor in {'referrer-policy':'no-referrer','cache-control':'no-store',
                'x-content-type-options':'nosniff','x-frame-options':'DENY'}.items():
            self.assertEqual(h[chave],valor)

    def test_permissions_policy_restritiva(self):
        partes=self.headers()['permissions-policy'].split(',')
        regras={p.strip().split('=')[0]:p.strip().split('=')[1] for p in partes}
        for recurso in ('camera','microphone','geolocation','payment','usb',
                'display-capture','fullscreen','accelerometer','gyroscope','magnetometer',
                'clipboard-read','clipboard-write'):
            self.assertEqual(regras[recurso],'()')
        self.assertTrue(all(valor=='()' for valor in regras.values()))

    def test_site_e_publicacao_estatica_preservados(self):
        self.assertEqual(self.hosting['public'],'public')
        self.assertFalse(set(self.hosting)-{'public','ignore','rewrites','headers'})
        projeto=json.loads((RAIZ/'.firebaserc').read_text(encoding='utf-8'))
        self.assertEqual(projeto['projects']['default'],'bot-promocoes-16589')
        self.assertNotIn('code=',self.html)
        self.assertNotIn('state=',self.html)


if __name__=='__main__': unittest.main()
