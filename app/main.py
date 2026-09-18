import os 
from dotenv import load_dotenv 

load_dotenv() 

client_id = os.getenv("MERCADO_LIVRE_CLIENT_ID")
redirect_uri = os.getenv("MERCADO_LIVRE_REDIRECT_URI")

print("Client ID carregado:", bool(client_id))
print("Redirect URI:", redirect_uri)