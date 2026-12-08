# 通过 Tailscale 上的 Windows PC 跳转访问内网设备 (`pc_jump`)

> **若本机 PC(A) 能 SSH 到开发机 B 与测试设备 C，但 B↔C 不通** —— 请用 **[`../dev_hub`](../dev_hub/)**（本机 MCP 部署/采日志）。详见 [38-devices.md](./38-devices.md)。

本目录脚本让你在**无需 Tailscale 管理后台权限**的前提下，将 Windows 10/11 PC 作为 SSH 跳板机（`ProxyJump`），在这台 Linux 电脑上直接用原生 `ssh` / `scp` 访问 PC 能连上的所有内网设备（如 `10.255.10.38`、`192.168.3.1` 等）。

---

## 第一步：在你的 Windows PC 上开启 OpenSSH 服务（仅首次执行一次）

在 Windows PC 上打开 PowerShell，进入本目录后运行 [`setup-win-sshd.ps1`](./setup-win-sshd.ps1)：

```powershell
cd D:\code_sync\pc_jump
powershell -ExecutionPolicy Bypass -File .\setup-win-sshd.ps1
```

> 脚本会自动弹出 UAC 请求管理员权限，点「是」即可。若自动提权失败，再右键 PowerShell →【以管理员身份运行】后重试。

> 如果该目录尚未同步到 Windows PC，也可以直接在管理员 PowerShell 中粘贴运行以下三行等效命令：
> ```powershell
> if (-not (Get-Service sshd -ErrorAction SilentlyContinue)) { Add-WindowsCapability -Online -Name (Get-WindowsCapability -Online | Where-Object Name -like 'OpenSSH.Server*').Name }
> Set-Service -Name sshd -StartupType Automatic; Start-Service sshd
> if (-not (Get-NetFirewallRule -Name "OpenSSH-Server-In-TCP" -ErrorAction SilentlyContinue)) { New-NetFirewallRule -Name 'OpenSSH-Server-In-TCP' -DisplayName 'OpenSSH Server (sshd)' -Enabled True -Direction Inbound -Protocol TCP -Action Allow -LocalPort 22 }
> ```
> 并记下你的 Windows 用户名（`echo $env:USERNAME`）和 PC 的 Tailscale IP（`tailscale ip -4`，形如 `100.x.x.x`）。

---

## 第二步：在这台 Linux 设备上运行一键配置

```bash
cd /home/lht/sync/pc_jump
./pc-jump.sh setup
```

或者一行命令直接指定参数（默认已包含 `10.255.10.*` 和 `192.168.3.*` 两个网段）：

```bash
/home/lht/sync/pc_jump/pc-jump.sh setup --pc-ip <PC的Tailscale_IP> --pc-user <Windows用户名>
```

脚本会自动：
1. 生成本机 SSH 密钥（如尚未生成）并将公钥推送到 Windows PC（已自动处理 Windows 管理员账户 `administrators_authorized_keys` 权限及无 BOM 编码问题，免去重复输 PC 密码）。
2. 在 `~/.ssh/config` 中写入受管 `ProxyJump` 规则。

---

## 第三步：日常使用

配置完成后，**无需每次调用脚本**，直接在任意终端使用系统自带的 `ssh` / `scp` / `rsync` 或 VS Code Remote-SSH 即可自动通过 PC 跳转：

```bash
# 直接 SSH 登录 PC 能连上的设备
ssh root@10.255.10.38
ssh admin@192.168.3.1

# 直接 SCP 传输文件
scp ./app.bin root@10.255.10.38:/tmp/
scp root@10.255.10.38:/var/log/syslog ./
```

### 常用维护与扩展命令

```bash
# 查看当前配置的跳板与网段状态
./pc-jump.sh status

# 测试本机到 PC 跳板连通性，以及让 PC 探测内网设备端口是否可达
./pc-jump.sh test 10.255.10.38
./pc-jump.sh test 192.168.3.1:22

# 新增其他需要走 PC 跳转的网段或单个 IP
./pc-jump.sh add 192.168.1.* 10.255.20.*

# 移除某个跳转网段
./pc-jump.sh remove 192.168.1.*

# 对未加入自动网段的临时 IP 直接跳转 ssh / scp
./pc-jump.sh ssh user@172.16.0.10
./pc-jump.sh scp ./test.txt user@172.16.0.10:/tmp/

# 额外功能：如果 192.168.3.1 是路由器 Web 管理页等非 SSH 服务，可将端口映射到本地
./pc-jump.sh forward 8080 192.168.3.1:80

# 一键卸载（干净移除 ~/.ssh/config 中的托管规则）
./pc-jump.sh uninstall
```
