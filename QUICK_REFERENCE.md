# LifeForge - Quick Reference

## 🚀 Essential Commands

### Start Everything
```bash
./lifeforge.sh start
```

### Enable Secure Access
```bash
sudo ./lifeforge.sh secure
```

### Check Status
```bash
./lifeforge.sh status
```

## 🔒 Security Levels

| Command | Security | Use Case |
|---------|----------|----------|
| `sudo ./lifeforge.sh secure` | 🔒 Secure | Daily usage |
| `sudo ./lifeforge.sh public` | 🔓 Internet | Testing |
| `sudo ./lifeforge.sh lock` | 🚫 None | Maintenance |

## 📋 All Commands

### Basic
- `./lifeforge.sh start` - Start services
- `./lifeforge.sh stop` - Stop services
- `./lifeforge.sh restart` - Restart services
- `./lifeforge.sh status` - Show status

### Security
- `sudo ./lifeforge.sh secure` - Secure access
- `sudo ./lifeforge.sh public` - Public access
- `sudo ./lifeforge.sh lock` - Block all access

### Maintenance
- `sudo ./lifeforge.sh update` - Update system
- `./lifeforge.sh backup` - Create backup
- `sudo ./lifeforge.sh restore file.tar.gz` - Restore backup

## 🔧 Access Setup

1. `sudo ./lifeforge.sh secure`
2. Access at `https://<your-vm-ip>` or the landing host **`lf.lan`** over HTTPS (if DNS configured). `tu.lan` remains a compatibility alias.

## 🌐 Access URLs

- **Landing**: **`lf.lan`** (HTTPS) or `https://<your-vm-ip>` (`tu.lan` is an alias)
- **Open WebUI**: `https://oweb.lf.lan` or `https://<your-vm-ip>`
- **n8n**: `https://n8n.lf.lan` or `https://<your-vm-ip>`
- **Pi-hole**: `https://pihole.lf.lan` or `https://<your-vm-ip>`

## 🚨 Troubleshooting

### Services not working?
```bash
./lifeforge.sh status
./lifeforge.sh restart
```

### Can't access services?
```bash
sudo ./lifeforge.sh secure
./lifeforge.sh status
```

### Need to update?
```bash
sudo ./lifeforge.sh update
```

### Something broken?
```bash
./lifeforge.sh backup
./lifeforge.sh restart
```

## 🌐 Pi-hole DNS

### How It Works
```
Host Machine
    ↓ DNS queries to VM
VM Pi-hole (<your-vm-ip>)
    ↓ Ad-blocking & filtering
Internet
```

### Benefits
- **Ad-blocking** for all DNS queries
- **DNS privacy** - all queries filtered through Pi-hole
- **Fast resolution** - local DNS server with caching
- **No DNS leaks** - all traffic goes through your private Pi-hole

## 🎯 Security Objective

**"Secure access control with easy management"** ✅

- Secure access by default
- Easy on/off switching
- Maximum security with flexibility
