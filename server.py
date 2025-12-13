"""
Script para iniciar o servidor web do spotDL com suporte ao endpoint /dl
"""

import asyncio
import logging
import sys
from pathlib import Path
import zipfile
import io
import json
from queue import Queue
from typing import Optional
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from uvicorn import Config, Server
from sse_starlette.sse import EventSourceResponse

from spotdl.download.downloader import Downloader
from spotdl.types.song import Song
from spotdl.types.playlist import Playlist
from spotdl.types.options import DownloaderOptions
from spotdl.utils.spotify import SpotifyClient


logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


SpotifyClient.init(
    client_id="5f573c9620494bae87890c0f08a60293",
    client_secret="212476d9b0f3472eaa762d90b19b0ba8",
    user_auth=False,
    cache_path=None,
    no_cache=True
)

# Criar aplicação FastAPI
app = FastAPI(
    title="Spotify Downloader API",
    description="API simples para download de músicas do Spotify",
    version="1.0.0"
)

# Configurar CORS para permitir acesso do frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Em produção, especifique os domínios permitidos
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],  # Expor header para o JavaScript
)

# Diretório temporário para downloads
DOWNLOAD_DIR = Path("./downloads").absolute()
DOWNLOAD_DIR.mkdir(exist_ok=True)

# Variável global para armazenar progresso
progress_data = {
    "status": "idle",
    "message": "",
    "current": 0,
    "total": 0
}

# Downloader instance (será criado por requisição)
downloader_settings = DownloaderOptions(
    output=str(DOWNLOAD_DIR / "{title}.{output-ext}"),
    format="mp3",
    threads=16,  # Máximo de threads para download
    log_level="WARNING",  # Menos logs = mais rápido
    simple_tui=True,
    bitrate="128k",  # Bitrate menor = download MUITO mais rápido
    restrict=False,
    print_errors=False,
    sponsor_block=False,  # Desabilitar sponsor block
    preload=True,  # Pré-carregar dados
    headless=True,  # Sem interface
)

# Número de downloads paralelos para playlists
MAX_PARALLEL_DOWNLOADS = 10


@app.get("/")
async def root():
    """Endpoint raiz com informações da API"""
    return {
        "message": "Spotify Downloader API",
        "version": "1.0.0",
        "endpoints": {
            "/dl": "GET - Baixar música (parâmetro: url)",
            "/health": "GET - Verificar status da API"
        }
    }


@app.get("/health")
async def health():
    """Verifica se a API está funcionando"""
    return {"status": "ok", "message": "API funcionando normalmente"}


@app.get("/progress")
async def get_progress():
    """Retorna o progresso atual do download"""
    return progress_data


@app.get("/dl")
def download(url: str = Query(..., description="URL do Spotify (música ou playlist)")):
    """
    Endpoint para download de músicas ou playlists do Spotify
    
    Args:
        url: URL completa do Spotify (música ou playlist)
    
    Returns:
        Arquivo MP3 da música ou ZIP da playlist
    """
    try:
        logger.info(f"Iniciando download para URL: {url}")
        
        # Verificar se é playlist ou música
        is_playlist = '/playlist/' in url
        
        if is_playlist:
            # Download de playlist
            return download_playlist(url)
        else:
            # Download de música individual
            return download_song(url)
        
    except Exception as e:
        logger.error(f"Erro ao processar download: {str(e)}", exc_info=True)
        return {"error": f"Erro ao baixar: {str(e)}"}, 500


def download_song(url: str):
    """Download de uma música individual"""
    global progress_data
    
    progress_data = {"status": "downloading", "message": "Buscando música...", "current": 0, "total": 1}
    
    # Criar downloader
    downloader = Downloader(downloader_settings)
    
    # Buscar informações da música
    song = Song.from_url(url)
    logger.info(f"Música encontrada: {song.name} - {song.artist}")
    
    progress_data = {"status": "downloading", "message": f"Baixando: {song.name}", "current": 1, "total": 1}
    
    # Download da música (método síncrono)
    _, file_path = downloader.search_and_download(song)
    
    if file_path is None or not file_path.exists():
        logger.error(f"Falha ao baixar: {song.name}")
        progress_data = {"status": "error", "message": f"Falha ao baixar: {song.name}", "current": 0, "total": 1}
        return {"error": f"Falha ao baixar: {song.name}"}, 500
    
    logger.info(f"Download concluído: {file_path}")
    progress_data = {"status": "completed", "message": "Download concluído!", "current": 1, "total": 1}
    
    # Retornar o arquivo com nome correto
    filename = f"{song.artist} - {song.name}.mp3"
    # Limpar caracteres inválidos
    filename = filename.replace("/", "-").replace("\\", "-").replace(":", "-").replace("*", "").replace("?", "").replace('"', "'").replace("<", "").replace(">", "").replace("|", "")
    
    from urllib.parse import quote
    filename_encoded = quote(filename)
    
    response = FileResponse(
        path=str(file_path),
        media_type="audio/mpeg",
        filename=filename,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"; filename*=UTF-8\'\'{filename_encoded}'
        }
    )
    
    # Adicionar callback para deletar arquivo após envio
    response.background = None
    
    # Agendar deleção do arquivo
    import atexit
    def delete_file():
        try:
            if file_path.exists():
                file_path.unlink()
                logger.info(f"Arquivo deletado: {file_path}")
        except Exception as e:
            logger.error(f"Erro ao deletar arquivo: {e}")
    
    # Usar threading para deletar após um delay (tempo para completar o download)
    import threading
    threading.Timer(30.0, delete_file).start()
    
    return response


def download_playlist(url: str):
    """Download de uma playlist completa como ZIP - VERSÃO PARALELA OTIMIZADA"""
    global progress_data
    
    logger.info(f"Baixando playlist: {url}")
    
    progress_data = {"status": "downloading", "message": "Buscando playlist...", "current": 0, "total": 0}
    
    # Buscar playlist
    playlist = Playlist.from_url(url)
    total_songs = len(playlist.songs)
    logger.info(f"Playlist encontrada: {playlist.name} - {total_songs} músicas")
    
    progress_data = {"status": "downloading", "message": f"Playlist: {playlist.name}", "current": 0, "total": total_songs}
    
    # Contador thread-safe para progresso
    download_counter = {"count": 0}
    counter_lock = threading.Lock()
    
    def download_single_song(song_data):
        """Função para download de uma música individual (para uso em threads)"""
        index, song = song_data
        try:
            # Criar downloader por thread para evitar conflitos
            downloader = Downloader(downloader_settings)
            
            with counter_lock:
                download_counter["count"] += 1
                current = download_counter["count"]
            
            progress_data["current"] = current
            progress_data["message"] = f"Baixando: {song.name} ({current}/{total_songs})"
            
            logger.info(f"Baixando {current}/{total_songs}: {song.name} - {song.artist}")
            _, file_path = downloader.search_and_download(song)
            
            if file_path and file_path.exists():
                return file_path
            return None
        except Exception as e:
            logger.error(f"Erro ao baixar {song.name}: {e}")
            return None
    
    # Download paralelo usando ThreadPoolExecutor
    downloaded_files = []
    songs_with_index = list(enumerate(playlist.songs, 1))
    
    with ThreadPoolExecutor(max_workers=MAX_PARALLEL_DOWNLOADS) as executor:
        # Submeter todos os downloads
        future_to_song = {executor.submit(download_single_song, song_data): song_data for song_data in songs_with_index}
        
        # Coletar resultados conforme completam
        for future in as_completed(future_to_song):
            result = future.result()
            if result:
                downloaded_files.append(result)
    
    if not downloaded_files:
        progress_data = {"status": "error", "message": "Nenhuma música foi baixada", "current": 0, "total": total_songs}
        return {"error": "Nenhuma música foi baixada da playlist"}, 500
    
    logger.info(f"Total de músicas baixadas: {len(downloaded_files)}")
    progress_data = {"status": "zipping", "message": "Criando arquivo ZIP...", "current": total_songs, "total": total_songs}
    
    # Criar ZIP em memória
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for file_path in downloaded_files:
            # Adicionar arquivo ao ZIP com nome relativo
            zip_file.write(file_path, file_path.name)
    
    zip_buffer.seek(0)
    
    progress_data = {"status": "completed", "message": "ZIP criado com sucesso!", "current": total_songs, "total": total_songs}
    
    # Deletar todos os arquivos MP3 após criar o ZIP
    def delete_files():
        try:
            import time
            time.sleep(30)  # Aguardar 30 segundos para garantir que o download completou
            for file_path in downloaded_files:
                try:
                    if file_path.exists():
                        file_path.unlink()
                        logger.info(f"Arquivo deletado: {file_path}")
                except Exception as e:
                    logger.error(f"Erro ao deletar {file_path}: {e}")
        except Exception as e:
            logger.error(f"Erro na deleção em lote: {e}")
    
    threading.Thread(target=delete_files, daemon=True).start()
    
    # Nome do arquivo ZIP
    playlist_name = playlist.name.replace("/", "-").replace("\\", "-").replace(":", "-").replace("*", "").replace("?", "").replace('"', "'").replace("<", "").replace(">", "").replace("|", "")
    zip_filename = f"{playlist_name}.zip"
    
    from urllib.parse import quote
    zip_filename_encoded = quote(zip_filename)
    
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{zip_filename}"; filename*=UTF-8\'\'{zip_filename_encoded}'
        }
    )


@app.on_event("shutdown")
async def shutdown_event():
    """Limpeza ao desligar o servidor"""
    logger.info("Encerrando servidor...")


def main():
    """Função principal para iniciar o servidor"""
    logger.info("=" * 60)
    logger.info("Spotify Downloader API")
    logger.info("=" * 60)
    logger.info(f"Diretório de downloads: {DOWNLOAD_DIR}")
    logger.info("Servidor iniciando em http://localhost:5000")
    logger.info("Pressione CTRL+C para parar")
    logger.info("=" * 60)
    
    # Configurar servidor
    config = Config(
        app=app,
        host="0.0.0.0",
        port=5000,
        log_level="info",
        loop="asyncio" if sys.platform != "win32" else "none",
    )
    
    server = Server(config)
    
    # Iniciar servidor
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    
    asyncio.run(server.serve())


if __name__ == "__main__":
    main()
