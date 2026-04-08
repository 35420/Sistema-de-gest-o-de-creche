import customtkinter as ctk
from tkinter import messagebox, filedialog
import sqlite3
from datetime import datetime, date
import hashlib
import csv
import os
import shutil
import threading
import re

ctk.set_appearance_mode("light")
ctk.set_default_color_theme("blue")

# ── CORES ─────────────────────────────────────────────────────────────────────
COR_FUNDO    = "#F0F2F5"
COR_SIDEBAR  = "#2C3E50"
COR_VERDE    = "#27AE60"
COR_VERMELHO = "#C0392B"
COR_AZUL     = "#2980B9"
COR_AMARELO  = "#F39C12"
COR_LARANJA  = "#E67E22"
COR_ROXO     = "#9B59B6"
COR_TITULO   = "#1A5276"
COR_CINZA    = "#95A5A6"

# ── BANCO DE DADOS ────────────────────────────────────────────────────────────
DB_PATH      = "creche.db"
BACKUP_DIR   = "backups"

def db_query(sql, params=()):
    try:
        conn = sqlite3.connect(DB_PATH)
        try:
            cur = conn.cursor()
            cur.execute(sql, params)
            return cur.fetchall()
        finally:
            conn.close()
    except sqlite3.Error as e:
        messagebox.showerror("Erro no Banco de Dados", str(e))
        return []

def db_run(sql, params=()):
    try:
        conn = sqlite3.connect(DB_PATH)
        try:
            cur = conn.cursor()
            cur.execute(sql, params)
            conn.commit()
            return True
        finally:
            conn.close()
    except sqlite3.Error as e:
        messagebox.showerror("Erro no Banco de Dados", str(e))
        return False

def hash_senha(senha):
    return hashlib.sha256(senha.encode()).hexdigest()

def _migrar_banco(conn):
    """
    Verifica se colunas necessárias existem e as adiciona caso estejam faltando.
    Isso resolve o problema de bancos de dados antigos criados antes de novas
    colunas serem adicionadas ao schema.
    """
    cur = conn.cursor()

    # Mapeamento: tabela -> lista de (coluna, definição)
    migracoes = {
        "alunos": [
            ("data_nasc",      "TEXT DEFAULT ''"),
            ("responsavel",    "TEXT DEFAULT ''"),
            ("telefone",       "TEXT DEFAULT ''"),
            ("alergia",        "TEXT DEFAULT ''"),
            ("remedio",        "TEXT DEFAULT ''"),
            ("horario",        "TEXT DEFAULT ''"),
            ("autorizado",     "TEXT DEFAULT ''"),
            ("presenca",       "TEXT DEFAULT 'Ausente'"),
            ("financeiro",     "TEXT DEFAULT 'Pendente'"),
            ("data_pagamento", "TEXT DEFAULT ''"),
            ("diario",         "TEXT DEFAULT ''"),
            ("foto_path",      "TEXT DEFAULT ''"),
        ],
        "usuarios": [
            ("perfil", "TEXT NOT NULL DEFAULT 'educador'"),
        ],
        "auditoria": [
            ("detalhes", "TEXT DEFAULT ''"),
        ],
    }

    for tabela, colunas in migracoes.items():
        # Verificar se a tabela existe antes de tentar obter info de colunas
        cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (tabela,)
        )
        if not cur.fetchone():
            continue  # tabela ainda não existe, será criada logo abaixo

        cur.execute(f"PRAGMA table_info({tabela})")
        colunas_existentes = {row[1] for row in cur.fetchall()}

        for coluna, definicao in colunas:
            if coluna not in colunas_existentes:
                try:
                    cur.execute(
                        f"ALTER TABLE {tabela} ADD COLUMN {coluna} {definicao}"
                    )
                except sqlite3.Error:
                    pass  # ignora se já existir por algum motivo

    conn.commit()


def iniciar_banco():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    # Habilitar WAL para melhor concorrência
    cur.execute("PRAGMA journal_mode=WAL")

    cur.execute("""
        CREATE TABLE IF NOT EXISTS alunos (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            nome           TEXT    NOT NULL,
            data_nasc      TEXT    DEFAULT '',
            responsavel    TEXT    DEFAULT '',
            telefone       TEXT    DEFAULT '',
            alergia        TEXT    DEFAULT '',
            remedio        TEXT    DEFAULT '',
            horario        TEXT    DEFAULT '',
            autorizado     TEXT    DEFAULT '',
            presenca       TEXT    DEFAULT 'Ausente',
            financeiro     TEXT    DEFAULT 'Pendente',
            data_pagamento TEXT    DEFAULT '',
            diario         TEXT    DEFAULT '',
            foto_path      TEXT    DEFAULT ''
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS presenca_historico (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            aluno_id   INTEGER NOT NULL,
            data       TEXT    NOT NULL,
            status     TEXT    NOT NULL DEFAULT 'Ausente',
            UNIQUE(aluno_id, data),
            FOREIGN KEY(aluno_id) REFERENCES alunos(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS pagamento_historico (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            aluno_id   INTEGER NOT NULL,
            mes_ref    TEXT    NOT NULL,
            status     TEXT    NOT NULL DEFAULT 'Pendente',
            data_pg    TEXT    DEFAULT '',
            FOREIGN KEY(aluno_id) REFERENCES alunos(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS usuarios (
            id     INTEGER PRIMARY KEY AUTOINCREMENT,
            login  TEXT    NOT NULL UNIQUE,
            senha  TEXT    NOT NULL,
            perfil TEXT    NOT NULL DEFAULT 'educador'
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS auditoria (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            usuario   TEXT    NOT NULL,
            acao      TEXT    NOT NULL,
            detalhes  TEXT    DEFAULT '',
            momento   TEXT    NOT NULL
        )
    """)

    conn.commit()

    # ── MIGRAÇÃO: adiciona colunas faltantes em bancos antigos ──
    _migrar_banco(conn)

    # Usuário padrão admin se não existir
    cur.execute("SELECT id FROM usuarios WHERE login='admin'")
    if not cur.fetchone():
        cur.execute(
            "INSERT INTO usuarios (login, senha, perfil) VALUES (?,?,?)",
            ("admin", hash_senha("1234"), "diretor")
        )

    conn.commit()
    conn.close()

    # Resetar presença ao iniciar novo dia
    _resetar_presenca_novo_dia()
    # Backup automático ao iniciar
    fazer_backup_silencioso()

def _resetar_presenca_novo_dia():
    hoje = date.today().isoformat()
    # Se não há registro de presença hoje, reseta todos para Ausente
    existente = db_query(
        "SELECT COUNT(*) FROM presenca_historico WHERE data=?", (hoje,)
    )
    if existente and existente[0][0] == 0:
        db_run("UPDATE alunos SET presenca='Ausente'")

def fazer_backup_silencioso():
    try:
        if not os.path.exists(BACKUP_DIR):
            os.makedirs(BACKUP_DIR)
        hoje = date.today().isoformat()
        destino = os.path.join(BACKUP_DIR, f"creche_backup_{hoje}.db")
        if not os.path.exists(destino) and os.path.exists(DB_PATH):
            shutil.copy2(DB_PATH, destino)
            # Manter apenas os 30 backups mais recentes
            backups = sorted([
                f for f in os.listdir(BACKUP_DIR) if f.endswith(".db")
            ])
            for antigo in backups[:-30]:
                os.remove(os.path.join(BACKUP_DIR, antigo))
    except Exception:
        pass

def registrar_auditoria(usuario, acao, detalhes=""):
    db_run(
        "INSERT INTO auditoria (usuario, acao, detalhes, momento) VALUES (?,?,?,?)",
        (usuario, acao, detalhes, datetime.now().strftime("%d/%m/%Y %H:%M:%S"))
    )

iniciar_banco()

# Usuário logado globalmente
USUARIO_LOGADO = {"login": "", "perfil": ""}


# ── APP ROOT ──────────────────────────────────────────────────────────────────
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Sistema de Administração – Creche")
        self.geometry("1200x820")
        self.configure(fg_color=COR_FUNDO)
        self.resizable(True, True)
        self._frame = None
        self.show(TelaLogin)

    def show(self, FrameClass, **kwargs):
        if self._frame:
            self._frame.destroy()
        self._frame = FrameClass(self, self.show, **kwargs)
        self._frame.pack(fill="both", expand=True)


# ── BASE FRAME ────────────────────────────────────────────────────────────────
class BaseFrame(ctk.CTkFrame):
    def __init__(self, master, navigate):
        super().__init__(master, fg_color=COR_FUNDO, corner_radius=0)
        self.navigate = navigate

    def _header(self, titulo, icone=""):
        bar = ctk.CTkFrame(self, fg_color=COR_SIDEBAR, height=56, corner_radius=0)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        ctk.CTkButton(
            bar, text="⬅  Voltar", width=110, height=34,
            fg_color="#3D5166", hover_color="#5D6D7E",
            command=lambda: self.navigate(Dashboard)
        ).pack(side="left", padx=12, pady=10)
        ctk.CTkLabel(
            bar, text=f"{icone}  {titulo}",
            text_color="white", font=("Arial", 17, "bold")
        ).pack(side="left", padx=10)
        # Mostrar usuário logado
        if USUARIO_LOGADO["login"]:
            ctk.CTkLabel(
                bar,
                text=f"👤 {USUARIO_LOGADO['login']} ({USUARIO_LOGADO['perfil']})",
                text_color="#BDC3C7", font=("Arial", 10)
            ).pack(side="right", padx=14)

    def _mini_card(self, parent, emoji, label, valor, cor):
        c = ctk.CTkFrame(parent, fg_color=cor, corner_radius=10)
        c.pack(fill="x", padx=10, pady=3)
        row = ctk.CTkFrame(c, fg_color="transparent")
        row.pack(fill="x", padx=12, pady=8)
        ctk.CTkLabel(row, text=emoji, font=("Arial", 20)).pack(side="left")
        info = ctk.CTkFrame(row, fg_color="transparent")
        info.pack(side="left", padx=10)
        lbl_num = ctk.CTkLabel(info, text=valor, text_color="white",
                               font=("Arial", 18, "bold"))
        lbl_num.pack(anchor="w")
        ctk.CTkLabel(info, text=label, text_color="white",
                     font=("Arial", 10)).pack(anchor="w")
        return lbl_num


# ── TELA DE LOGIN ─────────────────────────────────────────────────────────────
class TelaLogin(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self.configure(fg_color=COR_SIDEBAR)

        card = ctk.CTkFrame(self, fg_color="#1A2533", corner_radius=18)
        card.place(relx=0.5, rely=0.5, anchor="center", relwidth=0.36, relheight=0.62)

        ctk.CTkLabel(card, text="🏫", font=("Arial", 52)).pack(pady=(28, 4))
        ctk.CTkLabel(card, text="SISTEMA CRECHE", text_color="white",
                     font=("Arial", 20, "bold")).pack()
        ctk.CTkLabel(card, text="Acesse com suas credenciais",
                     text_color="#7F8C8D", font=("Arial", 11)).pack(pady=(2, 16))

        self.ent_user = ctk.CTkEntry(card, placeholder_text="Usuário", width=240, height=40)
        self.ent_user.pack(pady=5)
        self.ent_pass = ctk.CTkEntry(card, placeholder_text="Senha", width=240,
                                     height=40, show="*")
        self.ent_pass.pack(pady=5)
        self.ent_pass.bind("<Return>", lambda _: self._logar())

        ctk.CTkButton(
            card, text="ENTRAR", fg_color=COR_VERDE, hover_color="#1E8449",
            font=("Arial", 14, "bold"), width=240, height=42, command=self._logar
        ).pack(pady=16)

        ctk.CTkButton(
            card, text="⚙  Gerenciar Usuários", fg_color="#3D5166",
            hover_color="#5D6D7E", font=("Arial", 11), width=240, height=34,
            command=lambda: self.navigate(TelaUsuarios, origem="login")
        ).pack(pady=(0, 6))

        ctk.CTkLabel(card, text="Padrão inicial: admin / 1234",
                     text_color="#566573", font=("Arial", 10)).pack()

    def _logar(self):
        login = self.ent_user.get().strip()
        senha = hash_senha(self.ent_pass.get())
        res = db_query(
            "SELECT login, perfil FROM usuarios WHERE login=? AND senha=?",
            (login, senha)
        )
        if res:
            USUARIO_LOGADO["login"] = res[0][0]
            USUARIO_LOGADO["perfil"] = res[0][1]
            registrar_auditoria(login, "Login", "Acesso ao sistema")
            self.navigate(Dashboard)
        else:
            messagebox.showerror("Acesso Negado", "Usuário ou senha incorretos.")


# ── GERENCIAR USUÁRIOS ────────────────────────────────────────────────────────
class TelaUsuarios(BaseFrame):
    def __init__(self, master, navigate, origem="dashboard"):
        super().__init__(master, navigate)
        self.origem = origem
        bar = ctk.CTkFrame(self, fg_color=COR_SIDEBAR, height=56, corner_radius=0)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        destino = TelaLogin if origem == "login" else Dashboard
        ctk.CTkButton(
            bar, text="⬅  Voltar", width=110, height=34,
            fg_color="#3D5166", hover_color="#5D6D7E",
            command=lambda: self.navigate(destino)
        ).pack(side="left", padx=12, pady=10)
        ctk.CTkLabel(bar, text="⚙  Gerenciar Usuários", text_color="white",
                     font=("Arial", 17, "bold")).pack(side="left", padx=10)

        body = ctk.CTkFrame(self, fg_color="white", corner_radius=12)
        body.pack(fill="both", expand=True, padx=30, pady=20)

        # Formulário de novo usuário
        ctk.CTkLabel(body, text="Novo Usuário", font=("Arial", 14, "bold"),
                     text_color=COR_TITULO).pack(anchor="w", padx=20, pady=(16, 8))

        row1 = ctk.CTkFrame(body, fg_color="transparent")
        row1.pack(fill="x", padx=20)
        self.ent_login = ctk.CTkEntry(row1, placeholder_text="Login", height=36, width=200)
        self.ent_login.pack(side="left", padx=(0, 10))
        self.ent_nova_senha = ctk.CTkEntry(row1, placeholder_text="Senha",
                                           height=36, width=200, show="*")
        self.ent_nova_senha.pack(side="left", padx=(0, 10))
        self.perfil_var = ctk.StringVar(value="educador")
        ctk.CTkOptionMenu(row1, variable=self.perfil_var,
                          values=["diretor", "educador", "financeiro"],
                          width=140, height=36).pack(side="left", padx=(0, 10))
        ctk.CTkButton(row1, text="➕ Adicionar", fg_color=COR_VERDE,
                      hover_color="#1E8449", height=36,
                      command=self._adicionar).pack(side="left")

        ctk.CTkLabel(body, text="Usuários cadastrados", font=("Arial", 13, "bold"),
                     text_color=COR_TITULO).pack(anchor="w", padx=20, pady=(20, 6))

        self.scroll = ctk.CTkScrollableFrame(body, fg_color="transparent")
        self.scroll.pack(fill="both", expand=True, padx=20, pady=(0, 20))
        self._carregar()

    def _carregar(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        for login, perfil in db_query("SELECT login, perfil FROM usuarios ORDER BY login"):
            row = ctk.CTkFrame(self.scroll, fg_color="#F4F6F7", corner_radius=8)
            row.pack(fill="x", pady=3)
            ctk.CTkLabel(row, text=f"👤 {login}", font=("Arial", 12, "bold"),
                         text_color="#2C3E50", width=200, anchor="w").pack(
                side="left", padx=12, pady=8)
            cor_p = COR_AZUL if perfil == "diretor" else (
                COR_VERDE if perfil == "educador" else COR_AMARELO)
            ctk.CTkLabel(row, text=perfil, text_color=cor_p,
                         font=("Arial", 11, "bold")).pack(side="left", padx=10)
            if login != "admin":
                ctk.CTkButton(
                    row, text="Excluir", width=80, height=28,
                    fg_color=COR_VERMELHO, hover_color="#A93226",
                    font=("Arial", 10),
                    command=lambda l=login: self._excluir(l)
                ).pack(side="right", padx=10)

    def _adicionar(self):
        login = self.ent_login.get().strip()
        senha = self.ent_nova_senha.get()
        if not login or not senha:
            messagebox.showwarning("Atenção", "Preencha login e senha.")
            return
        ok = db_run(
            "INSERT INTO usuarios (login, senha, perfil) VALUES (?,?,?)",
            (login, hash_senha(senha), self.perfil_var.get())
        )
        if ok:
            registrar_auditoria(USUARIO_LOGADO["login"] or "setup",
                                "Usuário criado", login)
            self.ent_login.delete(0, "end")
            self.ent_nova_senha.delete(0, "end")
            self._carregar()

    def _excluir(self, login):
        if messagebox.askyesno("Confirmar", f"Excluir usuário '{login}'?"):
            db_run("DELETE FROM usuarios WHERE login=?", (login,))
            self._carregar()


# ── DASHBOARD ─────────────────────────────────────────────────────────────────
class Dashboard(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._build()

    def _build(self):
        for w in self.winfo_children():
            w.destroy()

        bar = ctk.CTkFrame(self, fg_color=COR_SIDEBAR, height=56, corner_radius=0)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        ctk.CTkLabel(bar, text="🏫  Dashboard – Creche", text_color="white",
                     font=("Arial", 18, "bold")).pack(side="left", padx=20)
        if USUARIO_LOGADO["login"]:
            ctk.CTkLabel(
                bar,
                text=f"👤 {USUARIO_LOGADO['login']} ({USUARIO_LOGADO['perfil']})",
                text_color="#BDC3C7", font=("Arial", 10)
            ).pack(side="left", padx=10)
        ctk.CTkButton(bar, text="🚪 Sair", width=80, fg_color=COR_VERMELHO,
                      command=self._sair).pack(side="right", padx=8, pady=10)
        ctk.CTkButton(bar, text="🔄 Atualizar", width=100, fg_color="#5D6D7E",
                      command=self._build).pack(side="right", padx=4, pady=10)
        ctk.CTkButton(bar, text="💾 Backup", width=90, fg_color=COR_ROXO,
                      command=self._backup_manual).pack(side="right", padx=4, pady=10)

        agora = datetime.now().strftime("%A, %d/%m/%Y  –  %H:%M")
        ctk.CTkLabel(self, text=f"📅  {agora}", text_color="#7F8C8D",
                     font=("Arial", 12)).pack(anchor="w", padx=22, pady=4)

        # Alertas de remédios na próxima hora
        self._alertas_remedios()

        # Aniversariantes do mês
        self._aniversariantes()

        rows = db_query(
            "SELECT presenca, financeiro, alergia, remedio FROM alunos")
        total     = len(rows)
        presentes = sum(1 for r in rows if r[0] == "Presente")
        ausentes  = total - presentes
        pagos     = sum(1 for r in rows if r[1] == "Pago")
        pendentes = total - pagos
        alergias  = sum(1 for r in rows if r[2] and r[2].strip())
        remedios  = sum(1 for r in rows if r[3] and r[3].strip())

        frame_cards = ctk.CTkFrame(self, fg_color="transparent")
        frame_cards.pack(fill="x", padx=20, pady=4)

        cards_info = [
            ("👶", "Total de Alunos",  str(total),     COR_SIDEBAR),
            ("✅", "Presentes Hoje",   str(presentes), COR_VERDE),
            ("❌", "Ausentes",         str(ausentes),  COR_CINZA),
            ("💰", "Pagamentos OK",    str(pagos),     COR_AZUL),
            ("⚠️", "Pendências",      str(pendentes), COR_VERMELHO),
            ("🤧", "Com Alergias",    str(alergias),  COR_LARANJA),
            ("💊", "Tomam Remédio",   str(remedios),  COR_ROXO),
        ]

        for emoji, label, valor, cor in cards_info:
            c = ctk.CTkFrame(frame_cards, fg_color=cor, corner_radius=12,
                             width=146, height=94)
            c.pack(side="left", padx=4, pady=4)
            c.pack_propagate(False)
            ctk.CTkLabel(c, text=emoji, font=("Arial", 22)).pack(pady=(8, 0))
            ctk.CTkLabel(c, text=valor, text_color="white",
                         font=("Arial", 20, "bold")).pack()
            ctk.CTkLabel(c, text=label, text_color="white",
                         font=("Arial", 9), wraplength=130).pack()

        frame_prog = ctk.CTkFrame(self, fg_color="white", corner_radius=10)
        frame_prog.pack(fill="x", padx=20, pady=4)
        perc = presentes / total if total > 0 else 0
        ctk.CTkLabel(
            frame_prog,
            text=f"  Taxa de Presença Hoje: {perc * 100:.0f}%  ({presentes}/{total})",
            font=("Arial", 13, "bold"), text_color=COR_TITULO
        ).pack(anchor="w", padx=14, pady=4)
        pb = ctk.CTkProgressBar(frame_prog, height=16,
                                progress_color=COR_VERDE, fg_color="#D5D8DC")
        pb.set(perc)
        pb.pack(fill="x", padx=14, pady=(0, 8))

        ctk.CTkLabel(self, text="Módulos do Sistema", font=("Arial", 14, "bold"),
                     text_color=COR_TITULO).pack(anchor="w", padx=22, pady=(6, 4))

        frame_mod = ctk.CTkFrame(self, fg_color="transparent")
        frame_mod.pack(fill="x", padx=20)

        modulos = [
            ("➕  Registro de Crianças", COR_SIDEBAR,  TelaCadastro),
            ("✅  Controle de Chamada",  COR_AZUL,     TelaChamada),
            ("💰  Gestão Financeira",    COR_VERDE,    TelaFinanceiro),
            ("📝  Diário e Ocorrências", COR_AMARELO,  TelaDiario),
            ("🍎  Cardápio e Alergias",  COR_LARANJA,  TelaCardapio),
            ("💊  Mural de Remédios",    COR_ROXO,     TelaRemedios),
            ("📊  Relatórios",           COR_AZUL,     TelaRelatorios),
            ("📋  Auditoria",            "#566573",    TelaAuditoria),
            ("⚙  Usuários",             "#7D6608",    TelaUsuarios),
        ]

        for i, (texto, cor, tela) in enumerate(modulos):
            ctk.CTkButton(
                frame_mod, text=texto, fg_color=cor,
                font=("Arial", 12, "bold"), height=44, corner_radius=10,
                command=lambda t=tela: self.navigate(t)
            ).grid(row=i // 3, column=i % 3, padx=5, pady=4, sticky="ew")

        for c in range(3):
            frame_mod.grid_columnconfigure(c, weight=1)

        # Tabela resumo
        frame_lista = ctk.CTkFrame(self, fg_color="white", corner_radius=10)
        frame_lista.pack(fill="both", expand=True, padx=20, pady=8)

        ctk.CTkLabel(frame_lista, text="👶  Alunos – Visão Geral",
                     font=("Arial", 13, "bold"), text_color=COR_TITULO).pack(
            anchor="w", padx=14, pady=6)

        hdr = ctk.CTkFrame(frame_lista, fg_color="#EBF5FB", corner_radius=6)
        hdr.pack(fill="x", padx=10, pady=2)
        for txt, w in [("Nome", 280), ("Presença", 130), ("Financeiro", 130),
                       ("Aniversário", 130)]:
            ctk.CTkLabel(hdr, text=txt, font=("Arial", 11, "bold"),
                         text_color=COR_TITULO, width=w, anchor="w").pack(
                side="left", padx=8, pady=4)

        scroll = ctk.CTkScrollableFrame(frame_lista, fg_color="transparent", height=100)
        scroll.pack(fill="both", expand=True, padx=10, pady=4)

        alunos = db_query(
            "SELECT nome, presenca, financeiro, data_nasc FROM alunos ORDER BY nome ASC"
        )
        if not alunos:
            ctk.CTkLabel(scroll, text="Nenhum aluno cadastrado ainda.",
                         text_color=COR_CINZA).pack(pady=16)

        hoje = date.today()
        for nome, presenca, financeiro, data_nasc in alunos:
            row = ctk.CTkFrame(scroll, fg_color="#F9F9F9", corner_radius=5)
            row.pack(fill="x", pady=2)
            ctk.CTkLabel(row, text=f"👶 {nome}", width=280, anchor="w",
                         font=("Arial", 11), text_color="black").pack(
                side="left", padx=8, pady=4)
            cor_p = COR_VERDE if presenca == "Presente" else COR_CINZA
            ctk.CTkLabel(row, text=presenca, width=130, text_color=cor_p,
                         font=("Arial", 11, "bold")).pack(side="left")
            cor_f = COR_VERDE if financeiro == "Pago" else COR_VERMELHO
            ctk.CTkLabel(row, text=financeiro, width=130, text_color=cor_f,
                         font=("Arial", 11, "bold")).pack(side="left")
            nasc_txt = ""
            if data_nasc:
                try:
                    nasc = datetime.strptime(data_nasc, "%d/%m/%Y")
                    if nasc.month == hoje.month:
                        nasc_txt = f"🎂 {data_nasc}"
                except Exception:
                    nasc_txt = data_nasc
            ctk.CTkLabel(row, text=nasc_txt, width=130, text_color=COR_LARANJA,
                         font=("Arial", 11)).pack(side="left")

    def _alertas_remedios(self):
        agora = datetime.now()
        hora_atual = agora.hour * 60 + agora.minute
        alunos = db_query(
            "SELECT nome, remedio, horario FROM alunos "
            "WHERE remedio != '' AND remedio IS NOT NULL AND horario != ''"
        )
        alertas = []
        for nome, remedio, horario in alunos:
            for h in horario.replace(";", ",").split(","):
                h = h.strip()
                try:
                    hm = datetime.strptime(h, "%Hh%M")
                    minutos = hm.hour * 60 + hm.minute
                    if 0 <= (minutos - hora_atual) <= 60:
                        alertas.append(f"⏰ {nome}: {remedio} às {h}")
                except Exception:
                    pass

        if alertas:
            alerta_frame = ctk.CTkFrame(self, fg_color="#F9EBEA",
                                        corner_radius=8,
                                        border_width=1, border_color=COR_VERMELHO)
            alerta_frame.pack(fill="x", padx=20, pady=4)
            ctk.CTkLabel(alerta_frame,
                         text="💊  Remédios na próxima hora: " + "   |   ".join(alertas),
                         text_color=COR_VERMELHO, font=("Arial", 11, "bold")).pack(
                anchor="w", padx=12, pady=6)

    def _aniversariantes(self):
        hoje = date.today()
        alunos = db_query("SELECT nome, data_nasc FROM alunos WHERE data_nasc != ''")
        aniversariantes = []
        for nome, data_nasc in alunos:
            try:
                nasc = datetime.strptime(data_nasc, "%d/%m/%Y")
                if nasc.month == hoje.month:
                    aniversariantes.append(f"🎂 {nome} ({data_nasc})")
            except Exception:
                pass
        if aniversariantes:
            frame = ctk.CTkFrame(self, fg_color="#FEF9E7",
                                 corner_radius=8,
                                 border_width=1, border_color=COR_AMARELO)
            frame.pack(fill="x", padx=20, pady=2)
            ctk.CTkLabel(frame,
                         text="Aniversariantes do mês: " + "   |   ".join(aniversariantes),
                         text_color="#7D6608", font=("Arial", 11, "bold")).pack(
                anchor="w", padx=12, pady=6)

    def _sair(self):
        registrar_auditoria(USUARIO_LOGADO["login"], "Logout", "")
        USUARIO_LOGADO["login"] = ""
        USUARIO_LOGADO["perfil"] = ""
        self.navigate(TelaLogin)

    def _backup_manual(self):
        try:
            if not os.path.exists(BACKUP_DIR):
                os.makedirs(BACKUP_DIR)
            ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            destino = os.path.join(BACKUP_DIR, f"creche_manual_{ts}.db")
            shutil.copy2(DB_PATH, destino)
            messagebox.showinfo("Backup", f"Backup salvo em:\n{destino}")
        except Exception as e:
            messagebox.showerror("Erro", str(e))


# ── COMPONENTE ITEM ALUNO (RETRÁTIL) ─────────────────────────────────────────
class ItemAluno(ctk.CTkFrame):
    def __init__(self, master, aluno, func_excluir, func_editar):
        super().__init__(master, fg_color="transparent")
        self.aberto = False

        self.card = ctk.CTkFrame(self, fg_color="#2C3E50", corner_radius=10)
        self.card.pack(fill="x", pady=3, padx=2)

        topo = ctk.CTkFrame(self.card, fg_color="transparent")
        topo.pack(fill="x", padx=10, pady=(8, 4))

        inicial = (aluno[1][0].upper() if aluno[1] else "?")
        badge_frame = ctk.CTkFrame(topo, fg_color=COR_AZUL, corner_radius=18,
                                   width=36, height=36)
        badge_frame.pack(side="left", padx=(0, 10))
        badge_frame.pack_propagate(False)
        ctk.CTkLabel(badge_frame, text=inicial, text_color="white",
                     font=("Arial", 15, "bold")).place(relx=0.5, rely=0.5,
                                                       anchor="center")

        info = ctk.CTkFrame(topo, fg_color="transparent")
        info.pack(side="left", expand=True, fill="x")
        ctk.CTkLabel(info, text=aluno[1], text_color="white",
                     font=("Arial", 13, "bold"), anchor="w").pack(anchor="w")

        # Calcular idade a partir da data de nascimento
        idade_txt = "  Idade não informada"
        if aluno[2]:
            try:
                nasc = datetime.strptime(aluno[2], "%d/%m/%Y")
                hoje = date.today()
                idade = hoje.year - nasc.year - (
                    (hoje.month, hoje.day) < (nasc.month, nasc.day))
                idade_txt = f"  {idade} anos  •  nasc. {aluno[2]}"
            except Exception:
                idade_txt = f"  {aluno[2]}"
        ctk.CTkLabel(info, text=idade_txt, text_color="#BDC3C7",
                     font=("Arial", 10), anchor="w").pack(anchor="w")

        badges = ctk.CTkFrame(topo, fg_color="transparent")
        badges.pack(side="left", padx=6)
        if aluno[5] and aluno[5].strip():
            b = ctk.CTkFrame(badges, fg_color=COR_LARANJA, corner_radius=6, height=20)
            b.pack(pady=1)
            ctk.CTkLabel(b, text="🤧 Alergia", text_color="white",
                         font=("Arial", 9, "bold")).pack(padx=6, pady=1)
        if aluno[6] and aluno[6].strip():
            b2 = ctk.CTkFrame(badges, fg_color=COR_ROXO, corner_radius=6, height=20)
            b2.pack(pady=1)
            ctk.CTkLabel(b2, text="💊 Remédio", text_color="white",
                         font=("Arial", 9, "bold")).pack(padx=6, pady=1)

        self.seta = ctk.CTkLabel(topo, text="▶", text_color="#7F8C8D",
                                 font=("Arial", 12, "bold"))
        self.seta.pack(side="right", padx=6)

        resumo = ctk.CTkFrame(self.card, fg_color="#253345", corner_radius=6)
        resumo.pack(fill="x", padx=10, pady=(0, 8))
        resp_txt = f"👤 {aluno[3]}" if aluno[3] else "👤 Responsável não informado"
        tel_txt  = f"  📞 {aluno[4]}" if aluno[4] else ""
        ctk.CTkLabel(resumo, text=resp_txt + tel_txt, text_color="#AEB6BF",
                     font=("Arial", 10), anchor="w").pack(anchor="w", padx=8, pady=4)

        for widget in [self.card, topo, info, resumo, self.seta, badges]:
            widget.bind("<Button-1>", lambda _: self._toggle())

        # Detalhes expandidos
        self._det = ctk.CTkFrame(self, fg_color="#F4F6F8", corner_radius=8)

        secoes = [
            ("👤  Contato", [
                ("Responsável", aluno[3]),
                ("Telefone",    aluno[4]),
                ("Autorizados", aluno[8]),
            ]),
            ("💊  Saúde", [
                ("Alergias",       aluno[5]),
                ("Remédio",        aluno[6]),
                ("Horário do Rem.", aluno[7]),
            ]),
        ]

        for titulo_sec, campos in secoes:
            sec_hdr = ctk.CTkFrame(self._det, fg_color="#E8EDF2", corner_radius=6)
            sec_hdr.pack(fill="x", padx=8, pady=(6, 2))
            ctk.CTkLabel(sec_hdr, text=titulo_sec, text_color=COR_TITULO,
                         font=("Arial", 11, "bold")).pack(anchor="w", padx=10, pady=3)
            for label, val in campos:
                f = ctk.CTkFrame(self._det, fg_color="transparent")
                f.pack(fill="x", padx=16, pady=1)
                ctk.CTkLabel(f, text=f"{label}:", text_color=COR_TITULO,
                             font=("Arial", 11, "bold"), width=110,
                             anchor="w").pack(side="left")
                ctk.CTkLabel(f, text=str(val or "—"), text_color="#2C3E50",
                             font=("Arial", 11)).pack(side="left")

        btn_row = ctk.CTkFrame(self._det, fg_color="transparent")
        btn_row.pack(pady=(6, 10), padx=10, fill="x")
        ctk.CTkButton(
            btn_row, text="✏  EDITAR", fg_color=COR_AZUL, hover_color="#1F618D",
            height=30, font=("Arial", 11, "bold"),
            command=lambda: func_editar(aluno[0])
        ).pack(side="left", expand=True, fill="x", padx=(0, 4))
        ctk.CTkButton(
            btn_row, text="🗑  EXCLUIR", fg_color=COR_VERMELHO,
            hover_color="#A93226", height=30, font=("Arial", 11, "bold"),
            command=lambda: func_excluir(aluno[0], aluno[1])
        ).pack(side="left", expand=True, fill="x", padx=(4, 0))

    def _toggle(self):
        if self.aberto:
            self._det.pack_forget()
            self.seta.configure(text="▶")
        else:
            self._det.pack(fill="x", padx=4, pady=(0, 4))
            self.seta.configure(text="▼")
        self.aberto = not self.aberto


# ── TELA CADASTRO ─────────────────────────────────────────────────────────────
class TelaCadastro(BaseFrame):
    def __init__(self, master, navigate, editar_id=None):
        super().__init__(master, navigate)
        self._header("Registro de Crianças", "➕")
        self.editar_id = editar_id

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)
        body.grid_columnconfigure(0, weight=3)
        body.grid_columnconfigure(1, weight=2)
        body.grid_rowconfigure(0, weight=1)

        form = ctk.CTkScrollableFrame(body, fg_color="white", corner_radius=12)
        form.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        form_hdr = ctk.CTkFrame(form, fg_color=COR_SIDEBAR, corner_radius=8)
        form_hdr.pack(fill="x", padx=12, pady=(12, 16))
        titulo_form = "✏  Editar Matrícula" if editar_id else "📋  Nova Matrícula"
        ctk.CTkLabel(form_hdr, text=titulo_form, text_color="white",
                     font=("Arial", 14, "bold")).pack(anchor="w", padx=14, pady=10)

        self.campos = {}

        def secao(parent, icone, titulo, cor):
            f = ctk.CTkFrame(parent, fg_color=cor, corner_radius=6)
            f.pack(fill="x", padx=12, pady=(10, 6))
            ctk.CTkLabel(f, text=f"{icone}  {titulo}", text_color="white",
                         font=("Arial", 12, "bold")).pack(anchor="w", padx=12, pady=6)

        def campo(parent, label, chave, placeholder=""):
            ctk.CTkLabel(parent, text=label, font=("Arial", 11),
                         text_color="#566573", anchor="w").pack(
                fill="x", padx=16, pady=(6, 0))
            e = ctk.CTkEntry(parent, height=36, placeholder_text=placeholder,
                             border_color="#D5D8DC", border_width=1)
            e.pack(fill="x", padx=16, pady=(0, 2))
            self.campos[chave] = e

        secao(form, "👶", "Dados da Criança", COR_SIDEBAR)
        campo(form, "Nome completo *", "nome", "Ex: Maria Souza")
        campo(form, "Data de nascimento (dd/mm/aaaa)", "data_nasc",
              "Ex: 15/03/2021")

        secao(form, "📞", "Responsável e Contato", COR_AZUL)
        campo(form, "Nome do responsável", "responsavel", "Ex: Ana Souza")
        campo(form, "Telefone / WhatsApp", "telefone", "Ex: (11) 99999-0000")
        campo(form, "Pessoas autorizadas a buscar", "autorizado",
              "Ex: Avó Maria, Tio João")

        secao(form, "💊", "Informações de Saúde", COR_ROXO)
        campo(form, "Alergias conhecidas", "alergia",
              "Ex: amendoim, lactose, pólen...")
        campo(form, "Remédio (nome e dose)", "remedio", "Ex: Dipirona 5ml")
        campo(form, "Horário do remédio", "horario",
              "Ex: 12h00, 15h30")

        ctk.CTkFrame(form, fg_color="#F0F2F5", height=2,
                     corner_radius=0).pack(fill="x", padx=12, pady=(14, 0))

        txt_btn = "💾  SALVAR ALTERAÇÕES" if editar_id else "💾  SALVAR MATRÍCULA"
        ctk.CTkButton(
            form, text=txt_btn, fg_color=COR_VERDE,
            hover_color="#1E8449", height=44, corner_radius=8,
            font=("Arial", 13, "bold"), command=self._salvar
        ).pack(fill="x", padx=12, pady=10)

        # Botão importar CSV
        ctk.CTkButton(
            form, text="📥  Importar CSV", fg_color=COR_AZUL,
            hover_color="#1F618D", height=36, corner_radius=8,
            font=("Arial", 11), command=self._importar_csv
        ).pack(fill="x", padx=12, pady=(0, 14))

        # Se estiver editando, pré-preenche os campos
        if editar_id:
            res = db_query("SELECT * FROM alunos WHERE id=?", (editar_id,))
            if res:
                a = res[0]
                mapa = {"nome": a[1], "data_nasc": a[2], "responsavel": a[3],
                        "telefone": a[4], "alergia": a[5], "remedio": a[6],
                        "horario": a[7], "autorizado": a[8]}
                for chave, val in mapa.items():
                    if val and chave in self.campos:
                        self.campos[chave].insert(0, val)

        # Lista direita
        frame_dir = ctk.CTkFrame(body, fg_color="#1A2533", corner_radius=12)
        frame_dir.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        list_hdr = ctk.CTkFrame(frame_dir, fg_color="#253345", corner_radius=8)
        list_hdr.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkLabel(list_hdr, text="👶  Alunos Cadastrados", text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12, pady=8)

        self.lbl_total = ctk.CTkLabel(frame_dir, text="", text_color="#7F8C8D",
                                      font=("Arial", 10))
        self.lbl_total.pack(anchor="w", padx=14, pady=(0, 4))

        self.busca_var = ctk.StringVar()
        self.busca_var.trace_add("write", lambda *_: self._atualizar_lista())
        ctk.CTkEntry(
            frame_dir, textvariable=self.busca_var,
            placeholder_text="🔍  Buscar por nome...",
            height=34, fg_color="#253345",
            text_color="white", placeholder_text_color="#7F8C8D",
            border_color="#3D5166", border_width=1
        ).pack(fill="x", padx=10, pady=(0, 8))

        self.frame_lista = ctk.CTkScrollableFrame(
            frame_dir, fg_color="transparent", corner_radius=8
        )
        self.frame_lista.pack(fill="both", expand=True, padx=6, pady=(0, 10))
        self._atualizar_lista()

    def _atualizar_lista(self):
        for w in self.frame_lista.winfo_children():
            w.destroy()
        termo = self.busca_var.get().strip().lower()
        alunos = db_query("SELECT * FROM alunos ORDER BY nome ASC")
        if termo:
            alunos = [a for a in alunos if termo in a[1].lower()]
        total = len(alunos)
        self.lbl_total.configure(
            text=f"  {total} aluno{'s' if total != 1 else ''}"
        )
        if not alunos:
            ctk.CTkLabel(self.frame_lista, text="Nenhum aluno encontrado.",
                         text_color=COR_CINZA, font=("Arial", 12)).pack(pady=20)
            return
        for aluno in alunos:
            ItemAluno(self.frame_lista, aluno,
                      self._excluir, self._editar).pack(fill="x")

    def _salvar(self):
        nome = self.campos["nome"].get().strip()
        if not nome:
            messagebox.showwarning("Atenção", "O nome da criança é obrigatório.")
            return

        # Validar data de nascimento
        data_nasc = self.campos["data_nasc"].get().strip()
        if data_nasc:
            try:
                datetime.strptime(data_nasc, "%d/%m/%Y")
            except ValueError:
                messagebox.showwarning("Atenção",
                                       "Data de nascimento inválida. Use dd/mm/aaaa.")
                return

        params = (
            nome, data_nasc,
            self.campos["responsavel"].get(),
            self.campos["telefone"].get(),
            self.campos["alergia"].get(),
            self.campos["remedio"].get(),
            self.campos["horario"].get(),
            self.campos["autorizado"].get()
        )

        if self.editar_id:
            ok = db_run(
                "UPDATE alunos SET nome=?,data_nasc=?,responsavel=?,telefone=?,"
                "alergia=?,remedio=?,horario=?,autorizado=? WHERE id=?",
                params + (self.editar_id,)
            )
            if ok:
                registrar_auditoria(USUARIO_LOGADO["login"],
                                    "Edição de aluno", nome)
                messagebox.showinfo("Sucesso", "Cadastro atualizado!")
                self.navigate(TelaCadastro)
        else:
            ok = db_run(
                "INSERT INTO alunos "
                "(nome,data_nasc,responsavel,telefone,alergia,remedio,horario,autorizado) "
                "VALUES (?,?,?,?,?,?,?,?)",
                params
            )
            if ok:
                registrar_auditoria(USUARIO_LOGADO["login"],
                                    "Novo aluno", nome)
                for e in self.campos.values():
                    e.delete(0, "end")
                self._atualizar_lista()
                messagebox.showinfo("Sucesso", "Matrícula salva com sucesso!")

    def _excluir(self, id_aluno, nome):
        if messagebox.askyesno("Confirmar Exclusão",
                               f"Excluir registro de {nome}?"):
            db_run("DELETE FROM alunos WHERE id=?", (id_aluno,))
            db_run("DELETE FROM presenca_historico WHERE aluno_id=?", (id_aluno,))
            registrar_auditoria(USUARIO_LOGADO["login"],
                                "Exclusão de aluno", nome)
            self._atualizar_lista()

    def _editar(self, id_aluno):
        self.navigate(TelaCadastro, editar_id=id_aluno)

    def _importar_csv(self):
        path = filedialog.askopenfilename(
            title="Selecionar CSV",
            filetypes=[("CSV", "*.csv"), ("Todos", "*.*")]
        )
        if not path:
            return
        try:
            importados = 0
            with open(path, newline="", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    nome = row.get("nome", "").strip()
                    if not nome:
                        continue
                    db_run(
                        "INSERT INTO alunos "
                        "(nome,data_nasc,responsavel,telefone,alergia,remedio,"
                        "horario,autorizado) VALUES (?,?,?,?,?,?,?,?)",
                        (
                            nome,
                            row.get("data_nasc", ""),
                            row.get("responsavel", ""),
                            row.get("telefone", ""),
                            row.get("alergia", ""),
                            row.get("remedio", ""),
                            row.get("horario", ""),
                            row.get("autorizado", ""),
                        )
                    )
                    importados += 1
            registrar_auditoria(USUARIO_LOGADO["login"],
                                "Importação CSV", f"{importados} alunos")
            messagebox.showinfo("Importação", f"{importados} aluno(s) importado(s)!")
            self._atualizar_lista()
        except Exception as e:
            messagebox.showerror("Erro na importação", str(e))


# ── TELA CHAMADA ──────────────────────────────────────────────────────────────
class TelaChamada(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._header("Controle de Chamada", "✅")

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=3)
        body.grid_rowconfigure(0, weight=1)

        self.painel = ctk.CTkFrame(body, fg_color="#1A2533", corner_radius=12)
        self.painel.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        hdr_p = ctk.CTkFrame(self.painel, fg_color="#253345", corner_radius=8)
        hdr_p.pack(fill="x", padx=10, pady=(10, 8))
        ctk.CTkLabel(hdr_p, text="📊  Resumo do Dia", text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12, pady=8)

        self.lbl_data = ctk.CTkLabel(
            self.painel, text=datetime.now().strftime("📅 %d/%m/%Y"),
            text_color="#7F8C8D", font=("Arial", 11))
        self.lbl_data.pack(pady=(0, 10))

        self.card_total    = self._mini_card(self.painel, "👶", "Total",     "—", COR_SIDEBAR)
        self.card_presente = self._mini_card(self.painel, "✅", "Presentes", "—", COR_VERDE)
        self.card_ausente  = self._mini_card(self.painel, "❌", "Ausentes",  "—", COR_CINZA)

        prog_frame = ctk.CTkFrame(self.painel, fg_color="#253345", corner_radius=8)
        prog_frame.pack(fill="x", padx=10, pady=(10, 4))
        ctk.CTkLabel(prog_frame, text="Taxa de presença", text_color="#BDC3C7",
                     font=("Arial", 10)).pack(anchor="w", padx=10, pady=(6, 2))
        self.prog_bar = ctk.CTkProgressBar(prog_frame, height=14,
                                           progress_color=COR_VERDE, fg_color="#3D5166")
        self.prog_bar.set(0)
        self.prog_bar.pack(fill="x", padx=10, pady=(0, 4))
        self.lbl_perc = ctk.CTkLabel(prog_frame, text="0%", text_color=COR_VERDE,
                                     font=("Arial", 12, "bold"))
        self.lbl_perc.pack(pady=(0, 8))

        ctk.CTkButton(
            self.painel, text="✅  Todos Presentes", fg_color=COR_VERDE,
            hover_color="#1E8449", height=38, font=("Arial", 12, "bold"),
            command=self._todos_presentes
        ).pack(fill="x", padx=10, pady=(10, 4))
        ctk.CTkButton(
            self.painel, text="❌  Todos Ausentes", fg_color="#566573",
            hover_color="#717D7E", height=38, font=("Arial", 12, "bold"),
            command=self._todos_ausentes
        ).pack(fill="x", padx=10, pady=(0, 4))

        ctk.CTkButton(
            self.painel, text="📲  Gerar Notificações",
            fg_color=COR_AMARELO, hover_color="#D68910", height=36,
            font=("Arial", 11, "bold"),
            command=self._gerar_notificacoes
        ).pack(fill="x", padx=10, pady=(0, 10))

        right = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        top_right = ctk.CTkFrame(right, fg_color="#EBF5FB", corner_radius=8)
        top_right.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkLabel(top_right, text="👶  Alunos", text_color=COR_TITULO,
                     font=("Arial", 13, "bold")).pack(side="left", padx=12, pady=8)

        self.filtro_chamada = ctk.StringVar(value="Todos")
        for opcao, cor in [("Todos", COR_SIDEBAR), ("Presente", COR_VERDE),
                           ("Ausente", COR_CINZA)]:
            ctk.CTkRadioButton(
                top_right, text=opcao, variable=self.filtro_chamada,
                value=opcao, fg_color=cor, hover_color=cor,
                command=self._carregar
            ).pack(side="left", padx=8, pady=8)

        self.scroll = ctk.CTkScrollableFrame(right, fg_color="transparent",
                                             corner_radius=8)
        self.scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._carregar()

    def _carregar(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        todos = db_query("SELECT id, nome, presenca FROM alunos ORDER BY nome ASC")
        total = len(todos)
        presentes = sum(1 for r in todos if r[2] == "Presente")
        ausentes = total - presentes
        perc = presentes / total if total > 0 else 0

        self.card_total.configure(text=str(total))
        self.card_presente.configure(text=str(presentes))
        self.card_ausente.configure(text=str(ausentes))
        self.prog_bar.set(perc)
        self.lbl_perc.configure(text=f"{perc * 100:.0f}%")

        filtro = self.filtro_chamada.get()
        alunos = todos if filtro == "Todos" else [r for r in todos if r[2] == filtro]

        if not alunos:
            ctk.CTkLabel(self.scroll, text="Nenhum aluno neste filtro.",
                         text_color=COR_CINZA, font=("Arial", 13)).pack(pady=30)
            return

        for id_, nome, status in alunos:
            f = ctk.CTkFrame(self.scroll, fg_color="#F8F9FA", corner_radius=10)
            f.pack(fill="x", pady=3, padx=4)

            cor_bg = COR_VERDE if status == "Presente" else "#BDC3C7"
            badge = ctk.CTkFrame(f, fg_color=cor_bg, corner_radius=16,
                                 width=34, height=34)
            badge.pack(side="left", padx=(10, 8), pady=8)
            badge.pack_propagate(False)
            ctk.CTkLabel(badge, text=(nome[0].upper() if nome else "?"),
                         text_color="white", font=("Arial", 13, "bold")).place(
                relx=0.5, rely=0.5, anchor="center")

            ctk.CTkLabel(f, text=nome, anchor="w", font=("Arial", 13),
                         text_color="#2C3E50").pack(side="left", expand=True,
                                                    fill="x")

            cor_btn = COR_VERDE if status == "Presente" else "#BDC3C7"
            texto_btn = "✅  Presente" if status == "Presente" else "❌  Ausente"
            ctk.CTkButton(
                f, text=texto_btn, width=140, height=32, fg_color=cor_btn,
                hover_color="#1E8449" if status == "Presente" else "#95A5A6",
                font=("Arial", 11, "bold"),
                command=lambda i=id_, s=status: self._alternar(i, s)
            ).pack(side="right", padx=10, pady=7)

    def _alternar(self, id_, status):
        novo = "Ausente" if status == "Presente" else "Presente"
        db_run("UPDATE alunos SET presenca=? WHERE id=?", (novo, id_))
        hoje = date.today().isoformat()
        db_run(
            "INSERT OR REPLACE INTO presenca_historico (aluno_id, data, status) "
            "VALUES (?,?,?)", (id_, hoje, novo)
        )
        registrar_auditoria(USUARIO_LOGADO["login"],
                            "Chamada", f"id={id_} → {novo}")
        self._carregar()

    def _todos_presentes(self):
        db_run("UPDATE alunos SET presenca='Presente'")
        hoje = date.today().isoformat()
        for row in db_query("SELECT id FROM alunos"):
            db_run(
                "INSERT OR REPLACE INTO presenca_historico "
                "(aluno_id, data, status) VALUES (?,?,'Presente')",
                (row[0], hoje)
            )
        self._carregar()

    def _todos_ausentes(self):
        db_run("UPDATE alunos SET presenca='Ausente'")
        hoje = date.today().isoformat()
        for row in db_query("SELECT id FROM alunos"):
            db_run(
                "INSERT OR REPLACE INTO presenca_historico "
                "(aluno_id, data, status) VALUES (?,?,'Ausente')",
                (row[0], hoje)
            )
        self._carregar()

    def _gerar_notificacoes(self):
        ausentes = db_query(
            "SELECT nome, responsavel, telefone FROM alunos "
            "WHERE presenca='Ausente' AND responsavel != ''"
        )
        if not ausentes:
            messagebox.showinfo("Notificações",
                                "Todos os alunos estão presentes ou sem responsável cadastrado.")
            return
        hoje = datetime.now().strftime("%d/%m/%Y")
        msgs = []
        for nome, resp, tel in ausentes:
            msgs.append(
                f"Olá {resp}, notamos a ausência de {nome} hoje ({hoje}). "
                f"Tudo bem? Entre em contato conosco."
            )
        texto = "\n\n".join(msgs)

        win = ctk.CTkToplevel(self)
        win.title("Notificações de Ausência")
        win.geometry("600x400")
        ctk.CTkLabel(win, text="Mensagens para copiar e enviar pelo WhatsApp:",
                     font=("Arial", 12, "bold")).pack(padx=16, pady=(12, 4),
                                                      anchor="w")
        txt = ctk.CTkTextbox(win, font=("Arial", 11))
        txt.pack(fill="both", expand=True, padx=16, pady=8)
        txt.insert("end", texto)


# ── TELA FINANCEIRO ───────────────────────────────────────────────────────────
class TelaFinanceiro(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._header("Gestão Financeira", "💰")

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=3)
        body.grid_rowconfigure(0, weight=1)

        self.painel = ctk.CTkFrame(body, fg_color="#1A2533", corner_radius=12)
        self.painel.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        hdr_p = ctk.CTkFrame(self.painel, fg_color="#253345", corner_radius=8)
        hdr_p.pack(fill="x", padx=10, pady=(10, 8))
        ctk.CTkLabel(hdr_p, text="💰  Resumo Financeiro", text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12, pady=8)

        ctk.CTkLabel(self.painel,
                     text=datetime.now().strftime("📅 %m/%Y"),
                     text_color="#7F8C8D", font=("Arial", 11)).pack(pady=(0, 10))

        self.card_total    = self._mini_card(self.painel, "👶", "Total",     "—", COR_SIDEBAR)
        self.card_pago     = self._mini_card(self.painel, "✅", "Pagos",     "—", COR_VERDE)
        self.card_pendente = self._mini_card(self.painel, "⚠️", "Pendentes", "—", COR_VERMELHO)

        prog_frame = ctk.CTkFrame(self.painel, fg_color="#253345", corner_radius=8)
        prog_frame.pack(fill="x", padx=10, pady=(10, 4))
        ctk.CTkLabel(prog_frame, text="Taxa de adimplência", text_color="#BDC3C7",
                     font=("Arial", 10)).pack(anchor="w", padx=10, pady=(6, 2))
        self.prog_bar = ctk.CTkProgressBar(prog_frame, height=14,
                                           progress_color=COR_VERDE, fg_color="#3D5166")
        self.prog_bar.set(0)
        self.prog_bar.pack(fill="x", padx=10, pady=(0, 4))
        self.lbl_perc = ctk.CTkLabel(prog_frame, text="0%", text_color=COR_VERDE,
                                     font=("Arial", 12, "bold"))
        self.lbl_perc.pack(pady=(0, 8))

        ctk.CTkButton(
            self.painel, text="✅  Marcar Todos como Pago",
            fg_color=COR_VERDE, hover_color="#1E8449", height=38,
            font=("Arial", 11, "bold"), command=self._todos_pago
        ).pack(fill="x", padx=10, pady=(10, 4))
        ctk.CTkButton(
            self.painel, text="⚠️  Marcar Todos Pendente",
            fg_color=COR_VERMELHO, hover_color="#A93226", height=38,
            font=("Arial", 11, "bold"), command=self._todos_pendente
        ).pack(fill="x", padx=10, pady=(0, 4))
        ctk.CTkButton(
            self.painel, text="📲  Gerar Cobranças",
            fg_color=COR_AMARELO, hover_color="#D68910", height=36,
            font=("Arial", 11, "bold"), command=self._gerar_cobrancas
        ).pack(fill="x", padx=10, pady=(0, 10))

        right = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        top_right = ctk.CTkFrame(right, fg_color="#EBF5FB", corner_radius=8)
        top_right.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkLabel(top_right, text="👶  Alunos", text_color=COR_TITULO,
                     font=("Arial", 13, "bold")).pack(side="left", padx=12, pady=8)

        self.filtro_fin = ctk.StringVar(value="Todos")
        for opcao, cor in [("Todos", COR_SIDEBAR), ("Pago", COR_VERDE),
                           ("Pendente", COR_VERMELHO)]:
            ctk.CTkRadioButton(
                top_right, text=opcao, variable=self.filtro_fin, value=opcao,
                fg_color=cor, hover_color=cor, command=self._carregar
            ).pack(side="left", padx=8, pady=8)

        self.scroll = ctk.CTkScrollableFrame(right, fg_color="transparent",
                                             corner_radius=8)
        self.scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._carregar()

    def _carregar(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        todos = db_query(
            "SELECT id, nome, financeiro, data_pagamento FROM alunos ORDER BY nome ASC"
        )
        total = len(todos)
        pagos = sum(1 for r in todos if r[2] == "Pago")
        pendentes = total - pagos
        perc = pagos / total if total > 0 else 0

        self.card_total.configure(text=str(total))
        self.card_pago.configure(text=str(pagos))
        self.card_pendente.configure(text=str(pendentes))
        self.prog_bar.set(perc)
        self.lbl_perc.configure(text=f"{perc * 100:.0f}%")

        filtro = self.filtro_fin.get()
        alunos = todos if filtro == "Todos" else [r for r in todos if r[2] == filtro]

        if not alunos:
            ctk.CTkLabel(self.scroll, text="Nenhum aluno neste filtro.",
                         text_color=COR_CINZA, font=("Arial", 13)).pack(pady=30)
            return

        for id_, nome, status, data_pg in alunos:
            pago = (status == "Pago")
            cor_borda = COR_VERDE if pago else COR_VERMELHO
            f = ctk.CTkFrame(self.scroll, fg_color="#F8F9FA", corner_radius=10,
                             border_width=2, border_color=cor_borda)
            f.pack(fill="x", pady=3, padx=4)

            icone_frame = ctk.CTkFrame(f, fg_color=cor_borda, corner_radius=10,
                                       width=34, height=34)
            icone_frame.pack(side="left", padx=(10, 8), pady=8)
            icone_frame.pack_propagate(False)
            ctk.CTkLabel(icone_frame, text="✅" if pago else "⚠️",
                         font=("Arial", 14)).place(relx=0.5, rely=0.5,
                                                   anchor="center")

            col = ctk.CTkFrame(f, fg_color="transparent")
            col.pack(side="left", expand=True, fill="x")
            ctk.CTkLabel(col, text=nome, anchor="w", font=("Arial", 13),
                         text_color="#2C3E50").pack(anchor="w")
            sub = (f"Pago em {data_pg}" if data_pg else
                   ("Em dia ✓" if pago else "Aguardando pagamento"))
            ctk.CTkLabel(col, text=sub, anchor="w", font=("Arial", 10),
                         text_color=COR_VERDE if pago else COR_CINZA).pack(anchor="w")

            ctk.CTkButton(
                f, text="✅  Pago" if pago else "⚠️  Pendente",
                width=140, height=32, fg_color=cor_borda,
                hover_color="#1E8449" if pago else "#A93226",
                font=("Arial", 11, "bold"),
                command=lambda i=id_, s=status: self._alternar(i, s)
            ).pack(side="right", padx=10, pady=7)

    def _alternar(self, id_, status):
        novo = "Pendente" if status == "Pago" else "Pago"
        data = datetime.now().strftime("%d/%m/%Y") if novo == "Pago" else ""
        db_run("UPDATE alunos SET financeiro=?, data_pagamento=? WHERE id=?",
               (novo, data, id_))
        mes_ref = datetime.now().strftime("%m/%Y")
        db_run(
            "INSERT OR REPLACE INTO pagamento_historico "
            "(aluno_id, mes_ref, status, data_pg) VALUES (?,?,?,?)",
            (id_, mes_ref, novo, data)
        )
        registrar_auditoria(USUARIO_LOGADO["login"],
                            "Financeiro", f"id={id_} → {novo}")
        self._carregar()

    def _todos_pago(self):
        data = datetime.now().strftime("%d/%m/%Y")
        db_run("UPDATE alunos SET financeiro='Pago', data_pagamento=?", (data,))
        self._carregar()

    def _todos_pendente(self):
        db_run("UPDATE alunos SET financeiro='Pendente', data_pagamento=''")
        self._carregar()

    def _gerar_cobrancas(self):
        pendentes = db_query(
            "SELECT nome, responsavel, telefone FROM alunos "
            "WHERE financeiro='Pendente' AND responsavel != ''"
        )
        if not pendentes:
            messagebox.showinfo("Cobranças",
                                "Não há pendências com responsável cadastrado.")
            return
        mes = datetime.now().strftime("%m/%Y")
        msgs = []
        for nome, resp, tel in pendentes:
            msgs.append(
                f"Olá {resp}, o pagamento de {nome} referente a {mes} "
                f"ainda está em aberto. Por favor, regularize até o final do mês."
            )
        texto = "\n\n".join(msgs)

        win = ctk.CTkToplevel(self)
        win.title("Mensagens de Cobrança")
        win.geometry("600x400")
        ctk.CTkLabel(win, text="Mensagens de cobrança para copiar:",
                     font=("Arial", 12, "bold")).pack(padx=16, pady=(12, 4),
                                                      anchor="w")
        txt = ctk.CTkTextbox(win, font=("Arial", 11))
        txt.pack(fill="both", expand=True, padx=16, pady=8)
        txt.insert("end", texto)


# ── TELA DIÁRIO ───────────────────────────────────────────────────────────────
class TelaDiario(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._header("Diário e Ocorrências", "📝")

        nomes_ids = db_query(
            "SELECT id, nome FROM alunos ORDER BY nome ASC")
        if not nomes_ids:
            vazio = ctk.CTkFrame(self, fg_color="white", corner_radius=12)
            vazio.pack(expand=True, padx=40, pady=40)
            ctk.CTkLabel(vazio, text="📭", font=("Arial", 48)).pack(pady=(30, 8))
            ctk.CTkLabel(vazio, text="Nenhum aluno cadastrado ainda.",
                         text_color=COR_CINZA, font=("Arial", 14)).pack(pady=(0, 30))
            return

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=3)
        body.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(body, fg_color="#1A2533", corner_radius=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        hdr_l = ctk.CTkFrame(left, fg_color="#253345", corner_radius=8)
        hdr_l.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkLabel(hdr_l, text="👶  Selecionar Aluno", text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12, pady=8)

        self.aluno_id_sel = ctk.IntVar(value=nomes_ids[0][0])
        scroll_nomes = ctk.CTkScrollableFrame(left, fg_color="transparent")
        scroll_nomes.pack(fill="both", expand=True, padx=8, pady=(0, 10))

        self.btns_alunos = {}
        for aid, nome in nomes_ids:
            btn = ctk.CTkButton(
                scroll_nomes, text=f"👶  {nome}", anchor="w",
                fg_color="#2C3E50", hover_color="#3D5166", height=38,
                font=("Arial", 12),
                command=lambda a=aid, n=nome: self._selecionar(a, n)
            )
            btn.pack(fill="x", pady=2)
            self.btns_alunos[aid] = btn

        self.right = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        self.right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        self.editor_hdr = ctk.CTkFrame(self.right, fg_color="#EBF5FB",
                                       corner_radius=8)
        self.editor_hdr.pack(fill="x", padx=10, pady=(10, 0))
        self.lbl_nome_sel = ctk.CTkLabel(self.editor_hdr, text="",
                                         text_color=COR_TITULO,
                                         font=("Arial", 14, "bold"))
        self.lbl_nome_sel.pack(side="left", padx=12, pady=10)
        self.lbl_ultima = ctk.CTkLabel(self.editor_hdr, text="",
                                       text_color=COR_CINZA, font=("Arial", 10))
        self.lbl_ultima.pack(side="right", padx=12)

        toolbar = ctk.CTkFrame(self.right, fg_color="#F4F6F7",
                               corner_radius=0, height=38)
        toolbar.pack(fill="x", padx=10, pady=(6, 0))
        toolbar.pack_propagate(False)
        ctk.CTkLabel(toolbar,
                     text="📝  Anotações, observações e ocorrências do dia",
                     text_color=COR_CINZA, font=("Arial", 10)).pack(
            side="left", padx=10, pady=8)

        self.txt = ctk.CTkTextbox(self.right, font=("Arial", 13),
                                  fg_color="#FAFAFA",
                                  border_color="#D5D8DC", border_width=1,
                                  wrap="word")
        self.txt.pack(fill="both", expand=True, padx=10, pady=8)

        rodape = ctk.CTkFrame(self.right, fg_color="#F4F6F7", corner_radius=8)
        rodape.pack(fill="x", padx=10, pady=(0, 10))
        self.lbl_ts = ctk.CTkLabel(rodape, text="", text_color=COR_CINZA,
                                   font=("Arial", 10))
        self.lbl_ts.pack(side="left", padx=12, pady=8)
        ctk.CTkButton(
            rodape, text="💾  Salvar Diário", fg_color=COR_VERDE,
            hover_color="#1E8449", height=36, width=160,
            font=("Arial", 12, "bold"), command=self._salvar
        ).pack(side="right", padx=10, pady=6)

        first_id, first_nome = nomes_ids[0]
        self._selecionar(first_id, first_nome)

    def _selecionar(self, aid, nome):
        self.aluno_id_sel.set(aid)
        self._nome_sel = nome
        for a_id, btn in self.btns_alunos.items():
            btn.configure(fg_color=COR_AZUL if a_id == aid else "#2C3E50")

        self.lbl_nome_sel.configure(text=f"📖  Diário de {nome}")
        self.lbl_ts.configure(
            text=f"Agora: {datetime.now().strftime('%d/%m/%Y %H:%M')}")

        res = db_query("SELECT diario FROM alunos WHERE id=?", (aid,))
        self.txt.delete("1.0", "end")
        if res and res[0][0] and res[0][0].strip():
            self.txt.insert("end", res[0][0])
            self.lbl_ultima.configure(text="Com anotações ✍️")
        else:
            self.lbl_ultima.configure(text="Sem anotações ainda")

    def _salvar(self):
        aid = self.aluno_id_sel.get()
        conteudo = self.txt.get("1.0", "end-1c").strip()
        db_run("UPDATE alunos SET diario=? WHERE id=?", (conteudo, aid))
        registrar_auditoria(USUARIO_LOGADO["login"],
                            "Diário salvo", f"id={aid}")
        self.lbl_ultima.configure(
            text=f"Salvo às {datetime.now().strftime('%H:%M')} ✓")
        messagebox.showinfo("Sucesso", f"Diário salvo com sucesso!")


# ── TELA CARDÁPIO ─────────────────────────────────────────────────────────────
class TelaCardapio(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._header("Cardápio e Alergias", "🍎")

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)
        body.grid_columnconfigure(0, weight=2)
        body.grid_columnconfigure(1, weight=3)
        body.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        hdr = ctk.CTkFrame(left, fg_color=COR_LARANJA, corner_radius=8)
        hdr.pack(fill="x", padx=10, pady=(10, 0))
        ctk.CTkLabel(hdr, text="🍎  Cardápio do Dia", text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12, pady=10)

        ctk.CTkLabel(left,
                     text="Informe os ingredientes separados por vírgula:",
                     text_color="#566573", font=("Arial", 11),
                     wraplength=280).pack(anchor="w", padx=14, pady=(12, 4))

        self.ent = ctk.CTkEntry(
            left, height=40,
            placeholder_text="Ex: arroz, feijão, frango, leite, ovo...",
            border_color=COR_LARANJA, border_width=2
        )
        self.ent.pack(fill="x", padx=14, pady=(0, 10))
        self.ent.bind("<Return>", lambda _: self._checar())

        ctk.CTkLabel(left, text="Ingredientes detectados:",
                     text_color="#566573", font=("Arial", 10)).pack(
            anchor="w", padx=14)
        self.frame_tags = ctk.CTkScrollableFrame(left, fg_color="#F4F6F7",
                                                 corner_radius=8, height=120)
        self.frame_tags.pack(fill="x", padx=14, pady=(4, 10))

        ctk.CTkButton(
            left, text="🔍  Conferir Alergias", fg_color=COR_LARANJA,
            hover_color="#D35400", height=44, corner_radius=8,
            font=("Arial", 13, "bold"), command=self._checar
        ).pack(fill="x", padx=14, pady=(0, 6))
        ctk.CTkButton(
            left, text="🗑  Limpar", fg_color="#BDC3C7",
            hover_color="#95A5A6", height=34,
            font=("Arial", 11), command=self._limpar
        ).pack(fill="x", padx=14, pady=(0, 14))

        info_hdr = ctk.CTkFrame(left, fg_color="#EBF5FB", corner_radius=6)
        info_hdr.pack(fill="x", padx=14, pady=(0, 4))
        ctk.CTkLabel(info_hdr, text="🤧  Alergias cadastradas",
                     text_color=COR_TITULO,
                     font=("Arial", 11, "bold")).pack(anchor="w", padx=10, pady=6)

        info_scroll = ctk.CTkScrollableFrame(left, fg_color="transparent",
                                             height=100)
        info_scroll.pack(fill="x", padx=14, pady=(0, 14))
        alunos_al = db_query(
            "SELECT nome, alergia FROM alunos "
            "WHERE alergia != '' AND alergia IS NOT NULL ORDER BY nome ASC"
        )
        if alunos_al:
            for nome, alergia in alunos_al:
                f = ctk.CTkFrame(info_scroll, fg_color="#FEF9E7", corner_radius=6)
                f.pack(fill="x", pady=2)
                ctk.CTkLabel(f, text=f"👶 {nome}", font=("Arial", 11, "bold"),
                             text_color="#2C3E50").pack(side="left", padx=8, pady=4)
                ctk.CTkLabel(f, text=alergia, font=("Arial", 10),
                             text_color=COR_LARANJA).pack(side="left")
        else:
            ctk.CTkLabel(info_scroll, text="Nenhuma alergia cadastrada.",
                         text_color=COR_CINZA, font=("Arial", 11)).pack(pady=8)

        self.right = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        self.right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        res_hdr = ctk.CTkFrame(self.right, fg_color="#EBF5FB", corner_radius=8)
        res_hdr.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkLabel(res_hdr, text="📋  Resultado da Verificação",
                     text_color=COR_TITULO,
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12, pady=8)

        self.res_scroll = ctk.CTkScrollableFrame(self.right,
                                                 fg_color="transparent")
        self.res_scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._estado_inicial()

    def _estado_inicial(self):
        for w in self.res_scroll.winfo_children():
            w.destroy()
        ctk.CTkLabel(self.res_scroll, text="🍽️", font=("Arial", 48)).pack(
            pady=(40, 8))
        ctk.CTkLabel(self.res_scroll,
                     text="Informe os ingredientes\ne clique em Conferir Alergias.",
                     text_color=COR_CINZA, font=("Arial", 13),
                     justify="center").pack()

    def _limpar(self):
        self.ent.delete(0, "end")
        for w in self.frame_tags.winfo_children():
            w.destroy()
        self._estado_inicial()

    def _checar(self):
        for w in self.frame_tags.winfo_children():
            w.destroy()
        for w in self.res_scroll.winfo_children():
            w.destroy()

        texto = self.ent.get().lower()
        ingredientes = [i.strip() for i in texto.split(",") if i.strip()]

        for ing in ingredientes:
            tag = ctk.CTkFrame(self.frame_tags, fg_color=COR_AZUL,
                               corner_radius=6)
            tag.pack(anchor="w", pady=2, padx=4)
            ctk.CTkLabel(tag, text=f"  {ing}  ", text_color="white",
                         font=("Arial", 11)).pack(pady=2)

        if not ingredientes:
            ctk.CTkLabel(self.res_scroll,
                         text="⚠️  Informe ao menos um ingrediente.",
                         text_color=COR_AMARELO, font=("Arial", 13)).pack(pady=30)
            return

        alunos = db_query(
            "SELECT nome, alergia FROM alunos "
            "WHERE alergia != '' AND alergia IS NOT NULL"
        )
        alertas, seguros = [], []

        for nome, alergia_raw in alunos:
            alergias_lista = [
                a.strip().lower()
                for a in re.split(r"[,;/]", alergia_raw)
                if a.strip()
            ]
            conflito = False
            for al in alergias_lista:
                for ing in ingredientes:
                    if (al == ing or
                            re.search(r'\b' + re.escape(al) + r'\b', ing) or
                            re.search(r'\b' + re.escape(ing) + r'\b', al)):
                        conflito = True
                        break
                if conflito:
                    break
            if conflito:
                alertas.append((nome, alergia_raw))
            else:
                seguros.append(nome)

        if alertas:
            cab = ctk.CTkFrame(self.res_scroll, fg_color=COR_VERMELHO,
                               corner_radius=8)
            cab.pack(fill="x", pady=(0, 10))
            ctk.CTkLabel(
                cab,
                text=f"⚠️  {len(alertas)} aluno(s) em risco com este cardápio!",
                text_color="white", font=("Arial", 13, "bold")
            ).pack(padx=14, pady=10)

            for nome, alergia in alertas:
                card = ctk.CTkFrame(self.res_scroll, fg_color="#FDEDEC",
                                    corner_radius=10, border_width=2,
                                    border_color=COR_VERMELHO)
                card.pack(fill="x", pady=4)
                top = ctk.CTkFrame(card, fg_color="transparent")
                top.pack(fill="x", padx=12, pady=(10, 4))
                ini = ctk.CTkFrame(top, fg_color=COR_VERMELHO, corner_radius=14,
                                   width=28, height=28)
                ini.pack(side="left", padx=(0, 8))
                ini.pack_propagate(False)
                ctk.CTkLabel(ini, text=(nome[0].upper()), text_color="white",
                             font=("Arial", 11, "bold")).place(relx=0.5,
                                                               rely=0.5,
                                                               anchor="center")
                ctk.CTkLabel(top, text=nome, font=("Arial", 13, "bold"),
                             text_color="#2C3E50").pack(side="left")
                ctk.CTkLabel(card, text=f"  🤧  Alérgico(a) a: {alergia}",
                             text_color=COR_VERMELHO,
                             font=("Arial", 11)).pack(anchor="w", padx=12,
                                                      pady=(0, 10))
        else:
            cab = ctk.CTkFrame(self.res_scroll, fg_color=COR_VERDE,
                               corner_radius=8)
            cab.pack(fill="x", pady=(0, 10))
            ctk.CTkLabel(cab,
                         text="✅  Nenhum conflito de alergia encontrado!",
                         text_color="white",
                         font=("Arial", 13, "bold")).pack(padx=14, pady=10)

        if seguros:
            ctk.CTkLabel(self.res_scroll,
                         text="Alunos sem restrição para este cardápio:",
                         text_color=COR_CINZA, font=("Arial", 10)).pack(
                anchor="w", pady=(10, 2))
            for nome in seguros:
                f = ctk.CTkFrame(self.res_scroll, fg_color="#EAFAF1",
                                 corner_radius=6)
                f.pack(fill="x", pady=2)
                ctk.CTkLabel(f, text=f"✅  {nome}", text_color=COR_VERDE,
                             font=("Arial", 11)).pack(anchor="w", padx=10,
                                                      pady=4)


# ── TELA REMÉDIOS ─────────────────────────────────────────────────────────────
class TelaRemedios(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._header("Mural de Remédios", "💊")

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)
        body.grid_columnconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=3)
        body.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(body, fg_color="#1A2533", corner_radius=12)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        hdr_l = ctk.CTkFrame(left, fg_color="#253345", corner_radius=8)
        hdr_l.pack(fill="x", padx=10, pady=(10, 8))
        ctk.CTkLabel(hdr_l, text="💊  Mural de Remédios", text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12,
                                                      pady=8)

        todos_rem = db_query(
            "SELECT nome, remedio, horario FROM alunos "
            "WHERE remedio != '' AND remedio IS NOT NULL"
        )
        total_rem = len(todos_rem)
        c = ctk.CTkFrame(left, fg_color=COR_ROXO, corner_radius=10)
        c.pack(fill="x", padx=10, pady=(0, 10))
        row_c = ctk.CTkFrame(c, fg_color="transparent")
        row_c.pack(fill="x", padx=12, pady=10)
        ctk.CTkLabel(row_c, text="💊", font=("Arial", 24)).pack(side="left")
        info_c = ctk.CTkFrame(row_c, fg_color="transparent")
        info_c.pack(side="left", padx=10)
        ctk.CTkLabel(info_c, text=str(total_rem), text_color="white",
                     font=("Arial", 22, "bold")).pack(anchor="w")
        ctk.CTkLabel(info_c, text="aluno(s) tomam remédio",
                     text_color="white", font=("Arial", 10)).pack(anchor="w")

        ctk.CTkLabel(left, text="🔍  Buscar aluno", text_color="#BDC3C7",
                     font=("Arial", 10)).pack(anchor="w", padx=14, pady=(6, 2))
        self.busca_rem = ctk.StringVar()
        self.busca_rem.trace_add("write", lambda *_: self._carregar())
        ctk.CTkEntry(
            left, textvariable=self.busca_rem,
            placeholder_text="Nome do aluno...",
            height=34, fg_color="#253345",
            text_color="white", placeholder_text_color="#7F8C8D",
            border_color="#3D5166", border_width=1
        ).pack(fill="x", padx=10, pady=(0, 10))

        ctk.CTkLabel(left, text="Alunos com remédio:", text_color="#BDC3C7",
                     font=("Arial", 10)).pack(anchor="w", padx=14)
        scroll_al = ctk.CTkScrollableFrame(left, fg_color="transparent")
        scroll_al.pack(fill="both", expand=True, padx=8, pady=(4, 10))

        for nome, remedio, horario in todos_rem:
            f = ctk.CTkFrame(scroll_al, fg_color="#253345", corner_radius=8)
            f.pack(fill="x", pady=2)
            ctk.CTkLabel(f, text=f"👶 {nome}", text_color="white",
                         font=("Arial", 11, "bold"), anchor="w").pack(
                anchor="w", padx=8, pady=(4, 0))
            ctk.CTkLabel(f, text=f"⏰ {horario or '—'}",
                         text_color="#BDC3C7",
                         font=("Arial", 10), anchor="w").pack(anchor="w",
                                                               padx=8,
                                                               pady=(0, 4))

        right = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        right.grid(row=0, column=1, sticky="nsew", padx=(10, 0))

        top_r = ctk.CTkFrame(right, fg_color="#EBF5FB", corner_radius=8)
        top_r.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkLabel(top_r, text="⏰  Agenda de Remédios", text_color=COR_TITULO,
                     font=("Arial", 13, "bold")).pack(side="left", padx=12,
                                                      pady=8)
        ctk.CTkLabel(top_r, text=datetime.now().strftime("📅 %d/%m/%Y"),
                     text_color=COR_CINZA, font=("Arial", 10)).pack(
            side="right", padx=12)

        self.mural_scroll = ctk.CTkScrollableFrame(right, fg_color="transparent")
        self.mural_scroll.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._carregar()

    def _carregar(self):
        for w in self.mural_scroll.winfo_children():
            w.destroy()

        termo = self.busca_rem.get().strip().lower()
        alunos = db_query(
            "SELECT horario, nome, remedio FROM alunos "
            "WHERE remedio != '' AND remedio IS NOT NULL ORDER BY horario ASC"
        )
        if termo:
            alunos = [a for a in alunos if termo in a[1].lower()]

        if not alunos:
            ctk.CTkLabel(self.mural_scroll, text="💊",
                         font=("Arial", 40)).pack(pady=(30, 8))
            ctk.CTkLabel(self.mural_scroll, text="Nenhum aluno encontrado.",
                         text_color=COR_CINZA, font=("Arial", 13)).pack()
            return

        grupos = {}
        for horario, nome, remedio in alunos:
            chave = (horario.strip() if horario and horario.strip()
                     else "Horário não definido")
            grupos.setdefault(chave, []).append((nome, remedio))

        cores_grupo = [COR_ROXO, COR_AZUL, COR_LARANJA, COR_VERDE, COR_AMARELO]
        for idx, (horario, itens) in enumerate(grupos.items()):
            cor = cores_grupo[idx % len(cores_grupo)]
            grp_hdr = ctk.CTkFrame(self.mural_scroll, fg_color=cor,
                                   corner_radius=8)
            grp_hdr.pack(fill="x", pady=(8, 2))
            ctk.CTkLabel(grp_hdr,
                         text=f"⏰  {horario}  —  {len(itens)} aluno(s)",
                         text_color="white",
                         font=("Arial", 12, "bold")).pack(anchor="w", padx=14,
                                                          pady=8)

            for nome, remedio in itens:
                card = ctk.CTkFrame(self.mural_scroll, fg_color="#F8F9FA",
                                    corner_radius=10, border_width=2,
                                    border_color=cor)
                card.pack(fill="x", pady=3, padx=6)
                ctk.CTkFrame(card, fg_color=cor, corner_radius=8,
                             width=6).pack(side="left", fill="y")
                ini_f = ctk.CTkFrame(card, fg_color=cor, corner_radius=14,
                                     width=32, height=32)
                ini_f.pack(side="left", padx=(8, 8), pady=8)
                ini_f.pack_propagate(False)
                ctk.CTkLabel(ini_f,
                             text=(nome[0].upper() if nome else "?"),
                             text_color="white",
                             font=("Arial", 12, "bold")).place(relx=0.5,
                                                               rely=0.5,
                                                               anchor="center")
                col = ctk.CTkFrame(card, fg_color="transparent")
                col.pack(side="left", expand=True, fill="x", pady=8)
                ctk.CTkLabel(col, text=nome, font=("Arial", 13, "bold"),
                             text_color="#2C3E50", anchor="w").pack(anchor="w")
                ctk.CTkLabel(col, text=f"💊  {remedio}", font=("Arial", 11),
                             text_color=COR_ROXO, anchor="w").pack(anchor="w")


# ── TELA RELATÓRIOS ───────────────────────────────────────────────────────────
class TelaRelatorios(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._header("Relatórios", "📊")

        body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=10)

        # ── Relatório de Frequência ──
        sec1 = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        sec1.pack(fill="x", pady=(0, 12))

        hdr1 = ctk.CTkFrame(sec1, fg_color=COR_AZUL, corner_radius=8)
        hdr1.pack(fill="x", padx=10, pady=(10, 0))
        ctk.CTkLabel(hdr1, text="📅  Histórico de Presença por Aluno",
                     text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12,
                                                      pady=10)

        row_f = ctk.CTkFrame(sec1, fg_color="transparent")
        row_f.pack(fill="x", padx=14, pady=10)

        nomes = db_query("SELECT id, nome FROM alunos ORDER BY nome ASC")
        self.aluno_rel = ctk.StringVar(
            value=f"{nomes[0][0]}|{nomes[0][1]}" if nomes else "")
        opcoes = [f"{a[0]}|{a[1]}" for a in nomes]
        ctk.CTkOptionMenu(row_f, variable=self.aluno_rel,
                          values=opcoes if opcoes else ["—"],
                          width=260, height=36).pack(side="left", padx=(0, 10))
        ctk.CTkButton(row_f, text="🔍  Ver Frequência", fg_color=COR_AZUL,
                      hover_color="#1F618D", height=36,
                      command=self._ver_frequencia).pack(side="left",
                                                         padx=(0, 10))
        ctk.CTkButton(row_f, text="📥  Exportar CSV",
                      fg_color=COR_VERDE, hover_color="#1E8449", height=36,
                      command=self._exportar_frequencia).pack(side="left")

        self.frame_freq = ctk.CTkScrollableFrame(sec1, fg_color="transparent",
                                                 height=160)
        self.frame_freq.pack(fill="x", padx=14, pady=(0, 10))

        # ── Relatório Financeiro ──
        sec2 = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        sec2.pack(fill="x", pady=(0, 12))

        hdr2 = ctk.CTkFrame(sec2, fg_color=COR_VERDE, corner_radius=8)
        hdr2.pack(fill="x", padx=10, pady=(10, 0))
        ctk.CTkLabel(hdr2, text="💰  Histórico Financeiro",
                     text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12,
                                                      pady=10)

        ctk.CTkButton(sec2, text="🔍  Ver Histórico de Pagamentos",
                      fg_color=COR_VERDE, hover_color="#1E8449", height=36,
                      command=self._ver_financeiro).pack(anchor="w", padx=14,
                                                         pady=10)

        self.frame_fin_hist = ctk.CTkScrollableFrame(sec2,
                                                     fg_color="transparent",
                                                     height=160)
        self.frame_fin_hist.pack(fill="x", padx=14, pady=(0, 10))

        # ── Resumo geral ──
        sec3 = ctk.CTkFrame(body, fg_color="white", corner_radius=12)
        sec3.pack(fill="x", pady=(0, 12))

        hdr3 = ctk.CTkFrame(sec3, fg_color=COR_ROXO, corner_radius=8)
        hdr3.pack(fill="x", padx=10, pady=(10, 0))
        ctk.CTkLabel(hdr3, text="👶  Resumo Geral dos Alunos",
                     text_color="white",
                     font=("Arial", 13, "bold")).pack(anchor="w", padx=12,
                                                      pady=10)

        ctk.CTkButton(sec3, text="📥  Exportar Lista Completa CSV",
                      fg_color=COR_ROXO, hover_color="#76448A", height=36,
                      command=self._exportar_alunos).pack(anchor="w", padx=14,
                                                          pady=10)

        alunos_all = db_query(
            "SELECT nome, data_nasc, responsavel, telefone, alergia, "
            "remedio, financeiro, presenca FROM alunos ORDER BY nome"
        )
        scroll_all = ctk.CTkScrollableFrame(sec3, fg_color="transparent",
                                            height=180)
        scroll_all.pack(fill="x", padx=14, pady=(0, 10))

        hdr_row = ctk.CTkFrame(scroll_all, fg_color="#EBF5FB", corner_radius=6)
        hdr_row.pack(fill="x", pady=2)
        for col_txt, col_w in [("Nome", 200), ("Nasc.", 90), ("Responsável", 160),
                               ("Alerg.", 80), ("Rem.", 80),
                               ("Fin.", 80), ("Pres.", 80)]:
            ctk.CTkLabel(hdr_row, text=col_txt, font=("Arial", 10, "bold"),
                         text_color=COR_TITULO, width=col_w,
                         anchor="w").pack(side="left", padx=4, pady=4)

        for row in alunos_all:
            nome, dn, resp, tel, al, rem, fin, pres = row
            r = ctk.CTkFrame(scroll_all, fg_color="#F9F9F9", corner_radius=4)
            r.pack(fill="x", pady=1)
            for val, w in [(nome, 200), (dn or "—", 90), (resp or "—", 160),
                           ("Sim" if al else "Não", 80),
                           ("Sim" if rem else "Não", 80),
                           (fin, 80), (pres, 80)]:
                cor_val = ("black" if val not in
                           ["Pago", "Pendente", "Presente", "Ausente",
                            "Sim", "Não"]
                           else (COR_VERDE if val in ["Pago", "Presente"]
                                 else (COR_VERMELHO if val in
                                       ["Pendente", "Ausente"] else
                                       (COR_LARANJA if val == "Sim"
                                        else COR_CINZA))))
                ctk.CTkLabel(r, text=val, width=w, anchor="w",
                             font=("Arial", 10), text_color=cor_val).pack(
                    side="left", padx=4, pady=3)

    def _ver_frequencia(self):
        for w in self.frame_freq.winfo_children():
            w.destroy()
        sel = self.aluno_rel.get()
        if "|" not in sel:
            return
        aid, nome = sel.split("|", 1)
        registros = db_query(
            "SELECT data, status FROM presenca_historico "
            "WHERE aluno_id=? ORDER BY data DESC",
            (int(aid),)
        )
        if not registros:
            ctk.CTkLabel(self.frame_freq,
                         text="Sem histórico de presença registrado.",
                         text_color=COR_CINZA).pack(pady=8)
            return
        total = len(registros)
        presentes = sum(1 for r in registros if r[1] == "Presente")
        ctk.CTkLabel(
            self.frame_freq,
            text=f"  {nome}  —  {presentes}/{total} dias presentes "
                 f"({presentes / total * 100:.0f}%)",
            font=("Arial", 12, "bold"), text_color=COR_TITULO
        ).pack(anchor="w", pady=(0, 6))

        hdr = ctk.CTkFrame(self.frame_freq, fg_color="#EBF5FB",
                           corner_radius=6)
        hdr.pack(fill="x", pady=2)
        ctk.CTkLabel(hdr, text="Data", width=120, font=("Arial", 10, "bold"),
                     text_color=COR_TITULO, anchor="w").pack(side="left",
                                                             padx=8, pady=4)
        ctk.CTkLabel(hdr, text="Status", width=100, font=("Arial", 10, "bold"),
                     text_color=COR_TITULO, anchor="w").pack(side="left",
                                                             padx=8, pady=4)

        for data, status in registros:
            row = ctk.CTkFrame(self.frame_freq, fg_color="#F9F9F9",
                               corner_radius=4)
            row.pack(fill="x", pady=1)
            ctk.CTkLabel(row, text=data, width=120, anchor="w",
                         font=("Arial", 11)).pack(side="left", padx=8, pady=4)
            cor = COR_VERDE if status == "Presente" else COR_CINZA
            ctk.CTkLabel(row, text=status, width=100, anchor="w",
                         text_color=cor, font=("Arial", 11, "bold")).pack(
                side="left", padx=8, pady=4)

    def _exportar_frequencia(self):
        sel = self.aluno_rel.get()
        if "|" not in sel:
            return
        aid, nome = sel.split("|", 1)
        registros = db_query(
            "SELECT data, status FROM presenca_historico "
            "WHERE aluno_id=? ORDER BY data DESC",
            (int(aid),)
        )
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialfile=f"frequencia_{nome.replace(' ', '_')}.csv"
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(["Aluno", "Data", "Status"])
                for data, status in registros:
                    writer.writerow([nome, data, status])
            messagebox.showinfo("Exportado", f"Arquivo salvo em:\n{path}")
        except Exception as e:
            messagebox.showerror("Erro", str(e))

    def _ver_financeiro(self):
        for w in self.frame_fin_hist.winfo_children():
            w.destroy()
        registros = db_query(
            "SELECT a.nome, p.mes_ref, p.status, p.data_pg "
            "FROM pagamento_historico p "
            "JOIN alunos a ON a.id = p.aluno_id "
            "ORDER BY p.mes_ref DESC, a.nome ASC"
        )
        if not registros:
            ctk.CTkLabel(self.frame_fin_hist,
                         text="Sem histórico financeiro registrado.",
                         text_color=COR_CINZA).pack(pady=8)
            return
        hdr = ctk.CTkFrame(self.frame_fin_hist, fg_color="#EBF5FB",
                           corner_radius=6)
        hdr.pack(fill="x", pady=2)
        for txt, w in [("Aluno", 220), ("Mês", 80), ("Status", 90),
                       ("Data Pag.", 100)]:
            ctk.CTkLabel(hdr, text=txt, width=w, font=("Arial", 10, "bold"),
                         text_color=COR_TITULO, anchor="w").pack(side="left",
                                                                  padx=8,
                                                                  pady=4)
        for nome, mes, status, data_pg in registros:
            row = ctk.CTkFrame(self.frame_fin_hist, fg_color="#F9F9F9",
                               corner_radius=4)
            row.pack(fill="x", pady=1)
            ctk.CTkLabel(row, text=nome, width=220, anchor="w",
                         font=("Arial", 11)).pack(side="left", padx=8, pady=3)
            ctk.CTkLabel(row, text=mes, width=80, anchor="w",
                         font=("Arial", 11)).pack(side="left", padx=8, pady=3)
            cor = COR_VERDE if status == "Pago" else COR_VERMELHO
            ctk.CTkLabel(row, text=status, width=90, anchor="w",
                         text_color=cor, font=("Arial", 11, "bold")).pack(
                side="left", padx=8, pady=3)
            ctk.CTkLabel(row, text=data_pg or "—", width=100, anchor="w",
                         font=("Arial", 11)).pack(side="left", padx=8, pady=3)

    def _exportar_alunos(self):
        alunos = db_query(
            "SELECT nome, data_nasc, responsavel, telefone, alergia, "
            "remedio, horario, autorizado, financeiro, presenca "
            "FROM alunos ORDER BY nome"
        )
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV", "*.csv")],
            initialfile="alunos_creche.csv"
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "nome", "data_nasc", "responsavel", "telefone",
                    "alergia", "remedio", "horario", "autorizado",
                    "financeiro", "presenca"
                ])
                writer.writerows(alunos)
            registrar_auditoria(USUARIO_LOGADO["login"],
                                "Exportação CSV", f"{len(alunos)} alunos")
            messagebox.showinfo("Exportado", f"Arquivo salvo em:\n{path}")
        except Exception as e:
            messagebox.showerror("Erro", str(e))


# ── TELA AUDITORIA ────────────────────────────────────────────────────────────
class TelaAuditoria(BaseFrame):
    def __init__(self, master, navigate):
        super().__init__(master, navigate)
        self._header("Log de Auditoria", "📋")

        body = ctk.CTkFrame(self, fg_color="white", corner_radius=12)
        body.pack(fill="both", expand=True, padx=20, pady=10)

        top = ctk.CTkFrame(body, fg_color="#EBF5FB", corner_radius=8)
        top.pack(fill="x", padx=10, pady=(10, 6))
        ctk.CTkLabel(top, text="📋  Registros de atividade do sistema",
                     text_color=COR_TITULO,
                     font=("Arial", 13, "bold")).pack(side="left", padx=12,
                                                      pady=8)
        ctk.CTkButton(top, text="🗑  Limpar log", fg_color=COR_VERMELHO,
                      hover_color="#A93226", width=100, height=30,
                      font=("Arial", 10),
                      command=self._limpar).pack(side="right", padx=10)

        hdr_row = ctk.CTkFrame(body, fg_color="#D6EAF8", corner_radius=6)
        hdr_row.pack(fill="x", padx=10, pady=2)
        for txt, w in [("Momento", 160), ("Usuário", 110), ("Ação", 150),
                       ("Detalhes", 300)]:
            ctk.CTkLabel(hdr_row, text=txt, width=w,
                         font=("Arial", 10, "bold"), text_color=COR_TITULO,
                         anchor="w").pack(side="left", padx=6, pady=4)

        self.scroll = ctk.CTkScrollableFrame(body, fg_color="transparent")
        self.scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self._carregar()

    def _carregar(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        registros = db_query(
            "SELECT momento, usuario, acao, detalhes "
            "FROM auditoria ORDER BY id DESC LIMIT 200"
        )
        if not registros:
            ctk.CTkLabel(self.scroll, text="Nenhum registro ainda.",
                         text_color=COR_CINZA).pack(pady=20)
            return
        for momento, usuario, acao, detalhes in registros:
            row = ctk.CTkFrame(self.scroll, fg_color="#F9F9F9",
                               corner_radius=4)
            row.pack(fill="x", pady=1)
            ctk.CTkLabel(row, text=momento, width=160, anchor="w",
                         font=("Arial", 10), text_color="#566573").pack(
                side="left", padx=6, pady=3)
            ctk.CTkLabel(row, text=usuario, width=110, anchor="w",
                         font=("Arial", 10, "bold"),
                         text_color=COR_AZUL).pack(side="left", padx=6,
                                                   pady=3)
            ctk.CTkLabel(row, text=acao, width=150, anchor="w",
                         font=("Arial", 10)).pack(side="left", padx=6,
                                                  pady=3)
            ctk.CTkLabel(row, text=detalhes or "—", width=300, anchor="w",
                         font=("Arial", 10),
                         text_color=COR_CINZA).pack(side="left", padx=6,
                                                    pady=3)

    def _limpar(self):
        if messagebox.askyesno("Confirmar",
                               "Deseja limpar todo o log de auditoria?"):
            db_run("DELETE FROM auditoria")
            self._carregar()


# ── INICIALIZAÇÃO ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    app = App()
    app.mainloop()