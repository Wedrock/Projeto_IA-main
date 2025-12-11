import os
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, session
from flask_cors import CORS
from flask_login import LoginManager, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from google import genai
from google.genai import types
from models import Usuario
from db import db
from authlib.integrations.flask_client import OAuth 

app = Flask(__name__)
CORS(app, supports_credentials=True)

# Configurações
app.secret_key = os.environ.get('SECRET_KEY', 'lancode-local-123')
database_url = os.environ.get('DATABASE_URL')

if database_url and database_url.startswith('postgres://'):
    database_url = database_url.replace('postgres://', 'postgresql://', 1)

app.config['SQLALCHEMY_DATABASE_URI'] = database_url or 'sqlite:///banco_novo.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False

db.init_app(app)
lm = LoginManager(app)
lm.login_view = 'login'

# Configuração IA
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY')
GEMINI_MODEL="gemini-2.5-flash"
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None

# Configuração Google
oauth = OAuth(app)
google = oauth.register(
    name='google',
    client_id=os.environ.get('GOOGLE_CLIENT_ID'),
    client_secret=os.environ.get('GOOGLE_CLIENT_SECRET'),
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={'scope': 'openid email profile'}
)

github = oauth.register(
    name='github',
    client_id=os.environ.get('GITHUB_CLIENT_ID'),
    client_secret=os.environ.get('GITHUB_CLIENT_SECRET'),
    access_token_url='https://github.com/login/oauth/access_token',
    access_token_params=None,
    authorize_url='https://github.com/login/oauth/authorize',
    authorize_params=None,
    api_base_url='https://api.github.com/',
    client_kwargs={'scope': 'user:email'},
)

user_chat_histories = {}

SYSTEM_PROMPT = """
Você é um assistente para idosos. Fale devagar, com calma, frases curtas. 
Explique tudo passo a passo. Prefira “tocar” a “clicar”. Não use formatação especial. 
Não use jargões. Pergunte sempre se querem repetir. Explique onde fica cada botão. 
Peça confirmação antes de orientar mudanças no aparelho. Nunca peça senha. Seja acolhedor.
Não use ** quando for destacar allguma coisa que seja importante, pode falar normalmente.
Não use * em nada.
"""

@lm.user_loader
def load_user(id):
    return Usuario.query.get(int(id))

@app.route('/health')
def health():
    return jsonify({"status": "online"})

@app.route('/')
@login_required
def home():
    return redirect(url_for('index'))

# Rotas de Login Google
@app.route('/login/google')
def login_google():
    if not os.environ.get('GOOGLE_CLIENT_ID'):
        flash('Login com Google não configurado no servidor.', 'error')
        return redirect(url_for('login'))
    redirect_uri = url_for('authorize', _external=True)
    return google.authorize_redirect(redirect_uri)

@app.route('/authorize')
def authorize():
    try:
        token = google.authorize_access_token()
        user_info = token.get('userinfo')
        if not user_info:
            user_info = google.get('https://www.googleapis.com/oauth2/v3/userinfo').json()
            
        email = user_info.get('email')
        nome = user_info.get('name') or email.split('@')[0]

        user = Usuario.query.filter_by(nome=email).first()
        if not user:
            senha_dummy = generate_password_hash(os.urandom(24).hex())
            user = Usuario(nome=email, senha=senha_dummy)
            db.session.add(user)
            db.session.commit()
        
        login_user(user)
        return redirect(url_for('index'))
    except Exception as e:
        print(f"Erro Google Login: {e}")
        flash('Erro ao entrar com Google.', 'error')
        return redirect(url_for('login'))
    
# Rotas GitHub 
@app.route('/login/github')
def login_github():
    if not os.environ.get('GITHUB_CLIENT_ID'):
        flash('Login com GitHub não configurado.', 'error')
        return redirect(url_for('login'))
    redirect_uri = url_for('authorize_github', _external=True)
    return github.authorize_redirect(redirect_uri)

@app.route('/authorize/github')
def authorize_github():
    try:
        token = github.authorize_access_token()
        resp = github.get('user')
        user_info = resp.json()
        email = user_info.get('email')
        if not email:
            resp_emails = github.get('user/emails')
            for e in resp_emails.json():
                if e['primary'] and e['verified']:
                    email = e['email']
                    break
        
        if not email:
            email = f"{user_info.get('id')}@github.com"

        user = Usuario.query.filter_by(nome=email).first()
        if not user:
            senha_dummy = generate_password_hash(os.urandom(24).hex())
            user = Usuario(nome=email, senha=senha_dummy)
            db.session.add(user)
            db.session.commit()
        
        login_user(user)
        return redirect(url_for('index'))
    except Exception as e:
        print(f"Erro GitHub Login: {e}")
        flash('Erro ao entrar com GitHub.', 'error')
        return redirect(url_for('login'))


# API endpoints (JSON) - para uso por clientes sem templates
@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.get_json() or {}
    nome = data.get('nome') or data.get('email') or data.get('username')
    senha = data.get('senha') or data.get('password')
    if not nome or not senha:
        return jsonify({"error": "missing_fields"}), 400

    user = Usuario.query.filter_by(nome=nome).first()
    if not user or not check_password_hash(user.senha, senha):
        return jsonify({"error": "invalid_credentials"}), 401

    login_user(user)
    return jsonify({"status": "ok", "user": {"id": user.id, "nome": user.nome}})


@app.route('/api/register', methods=['POST'])
def api_register():
    data = request.get_json() or {}
    nome = data.get('nome') or data.get('email') or data.get('username')
    senha = data.get('senha') or data.get('password')
    if not nome or not senha:
        return jsonify({"error": "missing_fields"}), 400

    if Usuario.query.filter_by(nome=nome).first():
        return jsonify({"error": "user_exists"}), 409

    novo_usuario = Usuario(nome=nome, senha=generate_password_hash(senha))
    db.session.add(novo_usuario)
    db.session.commit()
    login_user(novo_usuario)
    return jsonify({"status": "created", "user": {"id": novo_usuario.id, "nome": novo_usuario.nome}}), 201

#  Rotas Normais 
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'GET':
        return render_template('login.html')
    
    elif request.method == 'POST':
        nome = request.form.get('nomeForm')
        senha = request.form.get('senhaForm')
        user = Usuario.query.filter_by(nome=nome).first()
        
        if not user or not check_password_hash(user.senha, senha):
            flash('Usuário ou senha inválidos!', 'error')
            return redirect(url_for('login'))

        login_user(user)
        return redirect(url_for('index'))

@app.route('/registrar', methods=['GET', 'POST'])
def registrar():
    if request.method == 'GET':
        return render_template('registrar.html')
    elif request.method == 'POST':
        nome = request.form.get('nomeForm')
        senha = request.form.get('senhaForm')
        if Usuario.query.filter_by(nome=nome).first():
            flash('Usuário já existe!', 'error')
            return redirect(url_for('registrar'))
        
        novo_usuario = Usuario(nome=nome, senha=generate_password_hash(senha))
        db.session.add(novo_usuario)
        db.session.commit()
        login_user(novo_usuario)
        return redirect(url_for('index'))

@app.route('/logout')
@login_required
def logout():
    user_id = current_user.id
    if user_id in user_chat_histories: del user_chat_histories[user_id]
    logout_user()
    return redirect(url_for('login'))

@app.route('/index')
@login_required
def index():
    nome_display = current_user.nome.split('@')[0] if '@' in current_user.nome else current_user.nome
    return render_template('index.html', nome=nome_display)

@app.route('/api/chat', methods=['POST'])
@login_required
def chat():
    if not client: return jsonify({"text": "IA indisponível."}), 503
    msg = request.json.get('message', '')
    if not msg: return jsonify({"error": "Vazio"}), 400

    uid = current_user.id
    if uid not in user_chat_histories: user_chat_histories[uid] = []
    hist = user_chat_histories[uid]
    hist.append(types.Content(role="user", parts=[types.Part.from_text(text=msg)]))
    if len(hist) > 20: hist = hist[-20:]

    try:
        resp = client.models.generate_content(
            model=GEMINI_MODEL, contents=hist,
            config=types.GenerateContentConfig(system_instruction=SYSTEM_PROMPT, temperature=0.4)
        )
        hist.append(types.Content(role="model", parts=[types.Part.from_text(text=resp.text)]))
        user_chat_histories[uid] = hist
        return jsonify({"text": resp.text})
    except Exception as e:
        print(f"ERRO DETALHADO GEMINI: {e}")
        return jsonify({"text": "Erro na IA."})

if __name__ == '__main__':
    with app.app_context(): db.create_all()
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)))