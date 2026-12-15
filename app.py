import json

import boto3
import streamlit as st
from botocore.config import Config

REGION = "us-east-1"
FUNCTION_NAME = "kb-proyectos-agente"

# La Lambda del agente puede tardar; damos más tiempo de lectura que el default.
lambda_client = boto3.client(
    "lambda", region_name=REGION, config=Config(read_timeout=150, retries={"max_attempts": 2})
)

EJEMPLOS = [
    "¿Qué proyectos usan Lambda?",
    "¿Cuántos proyectos tienen un modelo de ML?",
    "¿Qué hace el proyecto de pagos?",
    "¿Qué tecnologías usa el proyecto de pedidos?",
]

CSS = """
<style>
    .block-container {max-width: 860px; padding-top: 2rem;}
    .titulo {font-size: 2.2rem; font-weight: 800; margin-bottom: 0;
             background: linear-gradient(90deg, #1F6FB5, #2E7D32);
             -webkit-background-clip: text; -webkit-text-fill-color: transparent;}
    .subtitulo {color: #6B7280; margin-top: 0; margin-bottom: 1.5rem;}
    div[data-testid="stChatMessage"] {border-radius: 14px; padding: 0.6rem 0.9rem;}
    .stButton button {text-align: left; border-radius: 10px;}
</style>
"""


def preguntar(pregunta: str) -> str:
    resp = lambda_client.invoke(
        FunctionName=FUNCTION_NAME,
        Payload=json.dumps({"pregunta": pregunta}).encode("utf-8"),
    )
    data = json.loads(resp["Payload"].read())
    if "errorMessage" in data:
        raise RuntimeError(data["errorMessage"])
    return data["respuesta"]


st.set_page_config(page_title="RepoMind AI", page_icon="🧠", layout="centered")
st.markdown(CSS, unsafe_allow_html=True)
st.markdown('<p class="titulo">RepoMind AI</p>', unsafe_allow_html=True)
st.markdown('<p class="subtitulo">Pregunta sobre los proyectos de la organización</p>', unsafe_allow_html=True)

if "historial" not in st.session_state:
    st.session_state.historial = []

pendiente = None
with st.sidebar:
    st.subheader("Ejemplos")
    for ejemplo in EJEMPLOS:
        if st.button(ejemplo, use_container_width=True):
            pendiente = ejemplo
    if st.button("Limpiar conversación", use_container_width=True):
        st.session_state.historial = []
        st.rerun()

for mensaje in st.session_state.historial:
    with st.chat_message(mensaje["rol"], avatar="🧑‍💻" if mensaje["rol"] == "user" else "🧠"):
        st.markdown(mensaje["texto"])

entrada = st.chat_input("Ej.: ¿Qué proyectos usan Lambda?")
pregunta = entrada or pendiente

if pregunta:
    st.session_state.historial.append({"rol": "user", "texto": pregunta})
    with st.chat_message("user", avatar="🧑‍💻"):
        st.markdown(pregunta)
    with st.chat_message("assistant", avatar="🧠"):
        with st.spinner("Consultando la documentación..."):
            try:
                respuesta = preguntar(pregunta)
            except Exception as error:
                respuesta = f"Ocurrió un error al consultar el agente: `{error}`"
        st.markdown(respuesta)
    st.session_state.historial.append({"rol": "assistant", "texto": respuesta})
