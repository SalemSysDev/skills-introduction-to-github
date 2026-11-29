# التجهيز للتشغيل الفعلي

## المتطلبات
- Python 3.10+، MySQL 8 أو MariaDB 10.6+، Nginx (موصى به).

## الخطوات (Linux)
```bash
sudo useradd -r -m -d /opt/salesys salesys
sudo -u salesys git clone <repo> /opt/salesys/src
cd /opt/salesys/src/salesys
sudo -u salesys python3 -m venv /opt/salesys/venv
sudo -u salesys /opt/salesys/venv/bin/pip install -r requirements.txt
sudo -u salesys cp .env.example .env    # عدّل القيم؛ SECRET_KEY: python3 -c "import secrets;print(secrets.token_hex(32))"
sudo -u salesys /opt/salesys/venv/bin/flask --app run init-db
sudo -u salesys /opt/salesys/venv/bin/flask --app run create-admin --username admin
```

### خدمة systemd — `/etc/systemd/system/salesys.service`
```ini
[Unit]
Description=Salesys
After=network.target mysql.service

[Service]
User=salesys
WorkingDirectory=/opt/salesys/src/salesys
EnvironmentFile=/opt/salesys/src/salesys/.env
ExecStart=/opt/salesys/venv/bin/gunicorn -w 4 -b 127.0.0.1:8000 --access-logfile - run:app
Restart=always

[Install]
WantedBy=multi-user.target
```

### Nginx
```nginx
server {
    listen 443 ssl;
    server_name erp.example.com;
    # ssl_certificate ... (Let's Encrypt)
    client_max_body_size 5m;
    location /static/ { alias /opt/salesys/src/salesys/app/static/; expires 7d; }
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

### Windows
`pip install -r requirements.txt` ثم: `waitress-serve --port=8000 run:app`

## قائمة التحقق قبل الإطلاق
- [ ] `APP_ENV=production` و`SECRET_KEY` عشوائي طويل.
- [ ] HTTPS مفعّل (`SESSION_COOKIE_SECURE=1`).
- [ ] مستخدم قاعدة بيانات بصلاحيات على قاعدة `salesys` فقط.
- [ ] ضبط `TZ` للمنطقة الزمنية الصحيحة (أوقات الحضور والفواتير تعتمد على وقت الخادم).
- [ ] مراجعة الإعدادات من الواجهة: اسم المنشأة، الرقم الضريبي، نسبة الضريبة، أوقات الدوام، أيام العطلة، قواعد الخصم.
- [ ] تغيير كلمة مرور المدير وعدم استخدام `seed-demo` في الإنتاج.
- [ ] نسخ احتياطي يومي:
  ```bash
  mysqldump --single-transaction --routines salesys | gzip > /backup/salesys-$(date +%F).sql.gz
  ```
