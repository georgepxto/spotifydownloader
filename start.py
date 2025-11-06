"""
Script para iniciar frontend e backend simultaneamente
"""
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

def main():
    print("=" * 60)
    print("   Spotify Downloader - Iniciando")
    print("=" * 60)
    print()
    
    # Diretório base
    base_dir = Path(__file__).parent
    web_dir = base_dir / "web"
    
    # Verificar se os diretórios existem
    if not web_dir.exists():
        print("ERRO: Pasta 'web' não encontrada!")
        input("Pressione Enter para sair...")
        sys.exit(1)
    
    print("[1/2] Iniciando servidor API na porta 5000...")
    
    # Iniciar servidor backend
    backend = subprocess.Popen(
        [sys.executable, "server.py"],
        cwd=base_dir,
        creationflags=subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0
    )
    
    time.sleep(3)
    
    print("[2/2] Iniciando frontend na porta 8080...")
    
    # Iniciar servidor frontend
    frontend = subprocess.Popen(
        [sys.executable, "-m", "http.server", "8080"],
        cwd=web_dir,
        creationflags=subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0
    )
    
    time.sleep(2)
    
    print()
    print("=" * 60)
    print("   Tudo pronto!")
    print("=" * 60)
    print()
    print("Backend:  http://localhost:5000")
    print("Frontend: http://localhost:8080")
    print()
    print("Abrindo navegador...")
    
    time.sleep(1)
    webbrowser.open("http://localhost:8080")
    
    print()
    print("Pressione Ctrl+C para parar os servidores...")
    print()
    
    try:
        # Manter o script rodando
        backend.wait()
    except KeyboardInterrupt:
        print("\n\nEncerrando servidores...")
        backend.terminate()
        frontend.terminate()
        
        try:
            backend.wait(timeout=5)
            frontend.wait(timeout=5)
        except subprocess.TimeoutExpired:
            backend.kill()
            frontend.kill()
        
        print("Servidores encerrados!")

if __name__ == "__main__":
    main()
