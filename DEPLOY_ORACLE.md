# Publicar en Oracle Cloud (Always Free)

Guía paso a paso para dejar el tracker en internet, con HTTPS y gratis, en una VM
*Always Free* de Oracle Cloud. No necesita GitHub Actions: la app trae su propio
planificador (rankings "In a day" una vez al día, después de las 00:10 UTC).

Resultado final:

```
Internet ──443/80──► Caddy (HTTPS automático) ──► app (uvicorn :8000) ──► SQLite en volumen Docker
```

Tiempo estimado: 30–45 min.

> Los nombres de menús de la consola de Oracle cambian a veces. Si algo no coincide
> exactamente, busca la opción equivalente.

---

## 1. Crear la cuenta

1. Regístrate en <https://www.oracle.com/cloud/free/>.
2. Pide tarjeta para verificar identidad. No cobra mientras uses solo recursos *Always Free*.
3. **Home region**: elige una cercana (p. ej. `EU Madrid`, `Germany Central (Frankfurt)`).
   **No se puede cambiar después** y los recursos Always Free solo existen en ella.

> **Recomendado:** cuando la cuenta esté activa, pásala a *Pay As You Go*
> (Billing → Upgrade). Sigue sin coste si no sales de los límites gratuitos, pero Oracle
> deja de reclamar instancias "inactivas" y hay más capacidad ARM disponible.
> Pon una alerta de presupuesto (Billing → Budgets) de 1 € para enterarte si algo cobra.

---

## 2. Crear la máquina virtual

Menú ☰ → **Compute → Instances → Create instance**.

| Campo | Valor |
| --- | --- |
| Name | `w159` |
| Image | **Canonical Ubuntu 24.04** (botón *Change image*) |
| Shape | **Ampere → VM.Standard.A1.Flex**, 1 OCPU, 6 GB RAM (sobra) |
| Networking | *Create new virtual cloud network* + *public subnet*, **Assign a public IPv4 address** ✔ |
| SSH keys | **Generate a key pair for me** → *Save private key* (guarda el `.key`) |
| Boot volume | por defecto (≈50 GB, dentro del gratis) |

Pulsa **Create**. Cuando esté en *Running*, apunta la **Public IP address**.

> Si sale *Out of capacity* con A1: prueba otro *Availability domain*, inténtalo más tarde,
> o usa el shape **VM.Standard.E2.1.Micro** (1 GB RAM, también Always Free). La app funciona
> en ambos.

---

## 3. Abrir los puertos 80 y 443 en Oracle

1. En la página de la instancia → **Primary VNIC → Subnet** → enlace a la subnet.
2. **Security Lists → Default Security List → Add Ingress Rules**. Añade dos reglas:

| Source CIDR | IP Protocol | Destination Port |
| --- | --- | --- |
| `0.0.0.0/0` | TCP | `80` |
| `0.0.0.0/0` | TCP | `443` |

El puerto 22 (SSH) ya viene abierto.

---

## 4. Conectarse por SSH (desde Windows)

En PowerShell, mueve la clave a tu carpeta de usuario y restringe permisos (OpenSSH rechaza
claves legibles por otros usuarios):

```powershell
Move-Item "$HOME\Downloads\ssh-key-*.key" "$HOME\.ssh\oracle_w159.key"
```

```powershell
icacls "$HOME\.ssh\oracle_w159.key" /inheritance:r /grant:r "$($env:USERNAME):R"
```

Conéctate (cambia la IP):

```powershell
ssh -i "$HOME\.ssh\oracle_w159.key" ubuntu@141.147.10.20
```

Todo lo que sigue se ejecuta **dentro del servidor**.

---

## 5. Preparar el servidor

Actualizar e instalar Docker y git desde los repositorios de Ubuntu:

```bash
sudo apt update && sudo apt -y upgrade
sudo apt -y install docker.io docker-compose-v2 git unattended-upgrades
sudo systemctl enable --now docker
sudo usermod -aG docker ubuntu
```

Las imágenes Ubuntu de Oracle traen un firewall (`iptables`) que bloquea todo salvo SSH.
Abre 80 y 443 y guarda las reglas:

```bash
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
```

Activa las actualizaciones de seguridad automáticas (responde *Yes*):

```bash
sudo dpkg-reconfigure -plow unattended-upgrades
```

Sal (`exit`) y vuelve a entrar por SSH para que el grupo `docker` tenga efecto.

---

## 6. Subir el código

**Opción A — repositorio público en GitHub:**

```bash
git clone https://github.com/Mofitex/w159_farm_stats.git
cd w159_farm_stats
```

**Opción B — repositorio privado o sin GitHub:** desde tu PC con Windows (PowerShell, en la
carpeta del proyecto), copia los archivos necesarios:

```powershell
scp -i "$HOME\.ssh\oracle_w159.key" -r app refresh.py requirements.txt Dockerfile .dockerignore docker-compose.yml Caddyfile .env.example ubuntu@141.147.10.20:~/w159_farm_stats/
```

(Si la carpeta no existe aún en el servidor, créala antes con `mkdir ~/w159_farm_stats`.)

---

## 7. Configurar dominio y variables

¿Tienes dominio propio? Crea un registro **A** que apunte a la IP pública del servidor.

¿No tienes? Usa **sslip.io**, gratis y sin registro: la IP con guiones + `.sslip.io`.
Para `141.147.10.20` → `141-147-10-20.sslip.io`.

```bash
cd ~/w159_farm_stats
cp .env.example .env
nano .env
```

Rellena al menos `DOMAIN`. `TW_CONTACT` es opcional (tu nick del foro, se añade al
User-Agent para que InnoGames sepa quién es; no pongas email). Guarda con `Ctrl+O`, `Enter`,
`Ctrl+X`.

---

## 8. Arrancar

```bash
docker compose up -d --build
docker compose logs -f
```

En los logs verás:

- Caddy obteniendo el certificado HTTPS (`certificate obtained successfully`).
- `Tracker ready for en159`.
- Si son más de las 00:10 UTC y no hay datos de hoy, la primera recogida (1–3 min).

Sal de los logs con `Ctrl+C` (los contenedores siguen corriendo).

Abre `https://TU_DOMINIO` en el navegador. ✅

Los contenedores tienen `restart: unless-stopped`: arrancan solos si la VM se reinicia.

---

## 9. Mantenimiento

**Ver estado y logs**

```bash
cd ~/w159_farm_stats
docker compose ps
docker compose logs --tail 100 app
```

**Actualizar a una versión nueva del código**

```bash
cd ~/w159_farm_stats
git pull                       # o vuelve a copiar con scp (paso 6B)
docker compose up -d --build
```

Los datos están en el volumen `appdata` y no se pierden al reconstruir.

**Copia de seguridad diaria de la base de datos**

```bash
mkdir -p ~/backups
crontab -e
```

Añade esta línea (copia a las 03:00 UTC y borra copias de más de 30 días):

```
0 3 * * * cd $HOME/w159_farm_stats && docker compose exec -T app python -c "import sqlite3; sqlite3.connect('/app/data/tracker.db').backup(sqlite3.connect('/app/data/backup.db'))" && docker compose cp app:/app/data/backup.db $HOME/backups/tracker-$(date +\%F).db && find $HOME/backups -name 'tracker-*.db' -mtime +30 -delete
```

> Usa la API de copia de SQLite en vez de copiar el archivo a mano: la base está en modo
> WAL y un `cp` directo puede dar una copia incompleta.

Para bajarte una copia a tu PC:

```powershell
scp -i "$HOME\.ssh\oracle_w159.key" "ubuntu@141.147.10.20:~/backups/tracker-*.db" .
```

**Desactivar el botón público "Refresh now"**: pon `ALLOW_PUBLIC_REFRESH=0` en `.env` y
ejecuta `docker compose up -d`.

---

## 10. Seguridad: checklist

- [ ] Solo 22, 80 y 443 abiertos en la Security List (paso 3).
- [ ] La clave `.key` solo en tu PC, nunca en el repositorio.
- [ ] `.env` no se sube a git (ya está en `.gitignore`).
- [ ] `unattended-upgrades` activo (paso 5).
- [ ] Alerta de presupuesto en Oracle.
- [ ] Opcional: limitar SSH a tu IP en la Security List (Source CIDR `TU_IP/32` en la regla del 22).

---

## Problemas frecuentes

| Síntoma | Causa / solución |
| --- | --- |
| La web no carga | Revisa paso 3 (Security List) y paso 5 (`iptables`). `curl -I http://localhost` en el servidor debe responder. |
| Caddy: error al obtener certificado | `DOMAIN` mal escrito, el registro DNS aún no apunta a la IP, o el puerto 80 está cerrado. |
| `permission denied ... docker.sock` | No volviste a entrar por SSH tras `usermod -aG docker`. |
| `Out of capacity` al crear la VM | Ver nota del paso 2. |
| La instancia se paró sola | Oracle reclama VMs Always Free con muy poco uso. Pasa la cuenta a *Pay As You Go* (paso 1). |
| "Rankings already collected today" | Normal: los rankings "In a day" se leen una vez al día tras las 00:10 UTC. |
