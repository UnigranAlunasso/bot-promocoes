import sqlite3

from caminhos import resolver_caminho_banco


CAMINHO_BANCO = resolver_caminho_banco()

def salvar_oferta(
    product_id,
    item_id,
    seller_id,
    preco,
    preco_original,
    desconto_percentual,
    moeda,
    official_store_id,
    frete_gratis
):
    conexao = sqlite3.connect(CAMINHO_BANCO, timeout=10)
    cursor = conexao.cursor()

    cursor.execute("""
        INSERT INTO offers (
            product_id,
            item_id,
            seller_id,
            preco,
            preco_original,
            desconto_percentual,
            moeda,
            official_store_id,
            frete_gratis
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        product_id,
        item_id,
        seller_id,
        preco,
        preco_original,
        desconto_percentual,
        moeda,
        official_store_id,
        frete_gratis
    ))

    conexao.commit()
    conexao.close()

def criar_tabela_ofertas():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS offers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            product_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            seller_id INTEGER,
            preco REAL NOT NULL,
            preco_original REAL,
            desconto_percentual REAL,
            moeda TEXT,
            official_store_id INTEGER,
            frete_gratis INTEGER,
            coletado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conexao.commit()
    conexao.close()

    print("Tabela offers criada/verificada com sucesso.")

def salvar_tendencia(keyword, url, fonte, posicao, tipo, ordem_api):
    conexao = sqlite3.connect(CAMINHO_BANCO, timeout=10)
    cursor = conexao.cursor()

    cursor.execute("""
        INSERT INTO trends (
        keyword, 
        url, 
        fonte, 
        posicao,
        tipo,
        ordem_api
        )
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
       keyword, 
       url, 
       fonte, 
       posicao,
       tipo,
       ordem_api
    ))

    conexao.commit()
    conexao.close() 


def criar_banco():
    conexao = sqlite3.connect(CAMINHO_BANCO)
    cursor = conexao.cursor
    cursor = conexao.execute("""
        CREATE TABLE IF NOT EXISTS trends (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            keyword TEXT NOT NULL,
            url TEXT,
            fonte TEXT NOT NULL,
            coletado_em DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    conexao.commit()
    conexao.close()

    print("Banco criado/verificado com sucesso.")

def adicionar_coluna_posicao():
   conexao = sqlite3.connect(CAMINHO_BANCO)
   cursor = conexao.cursor()

   try:
      cursor.execute("""
          ALTER TABLE trends
          ADD COLUMN posicao INTEGER
      """)

      conexao.commit
      print("Coluna posicao adicionada com sucesso.")

   except sqlite3.OperationalError as erro:
      if "duplicate column name" in str(erro):
         print("A coluna posicao já existe.")
      else:
         raise

   finally:
      conexao.close()

def adicionar_colunas_tipo():
   conexao = sqlite3.connect(CAMINHO_BANCO)
   cursor = conexao.cursor()

   try:
      cursor.execute("""
          ALTER TABLE trends
          ADD COLUMN tipo TEXT
      """)
      print("Coluna tipo aidiconada.")
   except sqlite3.OperationalError as erro:
      if "duplicate column name" in str(erro):
         print("A coluna tipo já existe.")
      else:
         raise
      
   try:
      cursor.execute("""
          ALTER TABLE trends
          ADD COLUMN ordem_api INTEGER
      """)
      print("Coluna ordem_api adicionada.")

   except sqlite3.OperationalError as erro:
      if "duplicate column name" in str(erro):
         print("A coluna ordem_api já existe.")
      else:
         raise
      conexao.commit()
      conexao.close()

def adicionar_colunas_eligibilidade():
   conexao = sqlite3.connect(CAMINHO_BANCO)
   cursor = conexao.cursor()

   cursor.execute("PRAGMA table_info(trends)")
   colunas = [coluna[1] for coluna in cursor.fetchall()]

   if "elegivel" not in colunas:
      cursor.execute("""
          ALTER TABLE trends
          ADD COLUMN elegivel INTEGER DEFAULT 1
      """)
      print("Coluna elegivel aidiconada.")
   else:
      print("A Coluna elegivel já existe.")

   if "motivo_bloqueio" not in colunas:
      cursor.execute("""
          ALTER TABLE trends
          ADD COLUMN motivo_bloqueio TEXT
      """)
      print("Coluna motivo_bloqueio adicionada.")
   else:
      print("A coluna motivo_bloqueio já existe.")

   conexao.commit()
   conexao.close()
         



if __name__ == "__main__":
    criar_banco()
    adicionar_colunas_tipo()
    adicionar_coluna_posicao()
    adicionar_colunas_eligibilidade()
    criar_tabela_ofertas()
    salvar_oferta()
