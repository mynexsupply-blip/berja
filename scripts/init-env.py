from pathlib import Path
import os
import secrets

p = Path(__file__).resolve().parents[1] / ".env"
try:
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    raise SystemExit(".env уже существует. Файл оставлен без изменений.")
with os.fdopen(fd, "w") as f:
    f.write(f"POSTGRES_ADMIN_PASSWORD={secrets.token_hex(32)}\nPOSTGRES_PASSWORD={secrets.token_hex(32)}\nADMIN_PASSWORD={secrets.token_urlsafe(32)}\nADMIN_USER=admin\nBERJA_PORT=8080\n")
print("Создан .env (0600). Пароль администратора находится в этом файле.")
