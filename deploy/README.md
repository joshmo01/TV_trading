# VPS Deployment Guide

This guide covers deploying the AI Trading system on a VPS using Ubuntu 22.04.

## Prerequisites

- Ubuntu 22.04 LTS
- Python 3.11+
- Nginx
- Certbot (for SSL)
- Git

Install prerequisites:
```bash
sudo apt update && sudo apt upgrade -y
sudo apt install -y python3.11 python3.11-venv nginx certbot python3-certbot-nginx git
```

## Clone Repository and Setup

```bash
git clone <your-repo> ai-trading
cd ai-trading
python3.11 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
cp .env.example .env
# Edit .env with your actual values
nano .env
```

## Initialize Database

```bash
.venv/bin/python -c "from server.database import init_db; init_db()"
```

## Install Systemd Service

The systemd service manages the FastAPI webhook server as a daemon.

```bash
sudo cp deploy/tradingview-webhook.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable tradingview-webhook
sudo systemctl start tradingview-webhook
```

Verify it's running:
```bash
sudo systemctl status tradingview-webhook
```

Check logs:
```bash
sudo journalctl -u tradingview-webhook -f
```

## Install Nginx Configuration

Configure Nginx as a reverse proxy for the FastAPI server.

```bash
sudo cp deploy/nginx.conf /etc/nginx/sites-available/trading
sudo ln -s /etc/nginx/sites-available/trading /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

Edit the server_name in the Nginx config:
```bash
sudo nano /etc/nginx/sites-available/trading
# Change "yourdomain.com" to your actual domain
```

## Enable SSL with Certbot

```bash
sudo certbot --nginx -d yourdomain.com
```

Certbot will auto-renew your certificate. Verify:
```bash
sudo certbot renew --dry-run
```

## Run Streamlit Dashboard (Optional)

Start the Streamlit dashboard on port 8501:

```bash
nohup .venv/bin/streamlit run dashboard/app.py --server.port 8501 &
```

Or run it in a screen session:
```bash
screen -S streamlit
.venv/bin/streamlit run dashboard/app.py --server.port 8501
# Detach: Ctrl+A then D
```

Access it via: `https://yourdomain.com/dashboard/`

## TradingView Alert Configuration

In your TradingView alert settings, set the webhook URL to:
```
https://yourdomain.com/webhook?token=YOUR_SECRET
```

Replace `YOUR_SECRET` with a secure token defined in your `.env` file.

## Test the Webhook

```bash
curl -X POST "https://yourdomain.com/webhook?token=YOUR_SECRET" \
  -H "Content-Type: application/json" \
  -d '{"ticker":"QQQ","action":"buy","price":450.00,"market":"US","timeframe":"1h"}'
```

Expected response: `{"status":"success"}`

## Monitoring and Logs

Monitor the FastAPI service:
```bash
sudo journalctl -u tradingview-webhook -f
```

Monitor Nginx:
```bash
sudo tail -f /var/log/nginx/access.log
sudo tail -f /var/log/nginx/error.log
```

## Troubleshooting

**Service won't start:**
```bash
sudo systemctl status tradingview-webhook
sudo journalctl -u tradingview-webhook -n 50
```

**Nginx errors:**
```bash
sudo nginx -t  # Test config
sudo systemctl reload nginx
```

**SSL certificate issues:**
```bash
sudo certbot renew --force-renewal
sudo certbot certificates
```

## Systemd Service Management

Start:
```bash
sudo systemctl start tradingview-webhook
```

Stop:
```bash
sudo systemctl stop tradingview-webhook
```

Restart:
```bash
sudo systemctl restart tradingview-webhook
```

Check status:
```bash
sudo systemctl status tradingview-webhook
```

View logs:
```bash
sudo journalctl -u tradingview-webhook -f
```

## Performance Tuning

For high-volume webhooks, consider:

1. Increase Nginx worker connections:
   ```bash
   sudo nano /etc/nginx/nginx.conf
   # Modify: worker_connections 2048;
   ```

2. Add process management (Gunicorn with multiple workers):
   Modify `ExecStart` in the systemd service to use Gunicorn instead of Uvicorn.

3. Enable Nginx caching for health checks:
   ```nginx
   location /health {
       proxy_pass http://127.0.0.1:8000;
       proxy_cache_valid 200 1s;
   }
   ```

## Backup Strategy

Backup your `.env` file and database:
```bash
sudo cp /home/ubuntu/ai-trading/.env /home/ubuntu/ai-trading/.env.backup
# Schedule daily backups via cron
```

## Security Best Practices

1. Keep tokens secure — use strong, random secrets in `.env`
2. Enable UFW firewall:
   ```bash
   sudo ufw allow 22/tcp
   sudo ufw allow 80/tcp
   sudo ufw allow 443/tcp
   sudo ufw enable
   ```

3. Use fail2ban to protect against brute force:
   ```bash
   sudo apt install fail2ban
   ```

4. Regularly update packages:
   ```bash
   sudo apt update && sudo apt upgrade -y
   ```
