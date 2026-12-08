# 在开发机 38 上经 Windows PC 访问设备（PC 不走 Tailscale）

> **2026-12 现状：** 网管策略下 **38 往往连不回 PC**（`172.20.28.99:22` 超时），本跳板方案不可用。  
> **请改用本机中枢 MCP：** [`../dev_hub/README.md`](../dev_hub/README.md)（A 同时 SSH 到 B/C，部署与采日志由 Cursor 调工具完成）。

## 目标（旧方案，仅当 38→PC SSH 通时）

- 开发服务器：`10.255.10.38`
- 本机 Windows PC：`172.20.28.99`（WLAN），已开 OpenSSH
- 设备可能地址：`192.168.3.1`、`172.20.65.*`、`10.254.208.3`

```text
38  --直连-->  Windows PC(172.20.28.99)  --局域网-->  设备
```

**说明：** 本机还有 `192.168.193.62`（ZeroTier 组网地址）。只有 38 也在同一 ZeroTier 网时才能用；你当前场景用 **`172.20.28.99`**。

本说明与 `setup-38-devices.sh` 是新增文件，不改原来的 `pc-jump.sh` / `setup-win-sshd.ps1`。

---

## 在 38 上改跳板地址并加设备网段

```bash
cd ~/sync/pc_jump          # 或你的实际目录；若脚本在 ~/sync/ 根目录则按实际路径
chmod +x setup-38-devices.sh

# 用 PC 的 WLAN 地址重配跳板（覆盖之前误用的 192.168.193.62）
./setup-38-devices.sh --pc-ip 172.20.28.99 --pc-user lvhaitao
```

若一键脚本不在 `pc_jump` 下、而是直接调 `pc-jump.sh`：

```bash
./pc-jump.sh setup \
  --pc-ip 172.20.28.99 \
  --pc-user lvhaitao \
  --routes "192.168.3.* 172.20.65.* 10.254.208.*"
```

---

## 验证

```bash
# 先确认 38 能到 PC
ping -c 2 172.20.28.99

./pc-jump.sh test
./pc-jump.sh test 192.168.3.1:22
./pc-jump.sh test 10.254.208.3:22
./pc-jump.sh test 172.20.65.10:22

ssh root@192.168.3.1
ssh root@10.254.208.3
ssh root@172.20.65.10
```

---

## 设备网段

- `192.168.3.*`（含 `192.168.3.1`）
- `172.20.65.*`
- `10.254.208.*`（含 `10.254.208.3`）

---

## 排障：ping 通但 ssh 超时

常见原因：Wi‑Fi 被标成「公用网络」，而 OpenSSH 防火墙规则默认只放行「专用」。

在 PC 上运行新增脚本（不改 `setup-win-sshd.ps1`）：

```powershell
cd D:\code_sync\pc_jump
powershell -ExecutionPolicy Bypass -File .\fix-win-sshd-firewall.ps1
```

然后回 38 再执行：`./pc-jump.sh test`
