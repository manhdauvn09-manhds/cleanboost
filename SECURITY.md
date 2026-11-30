# CleanBoost — Security Audit (2026-11-29)

Phạm vi: toàn bộ source (~9.500 dòng) + dependencies. Công cụ: rà thủ công
theo luồng dữ liệu nguy hiểm (subprocess / netsh / PowerShell / file IO /
network) + **bandit 1.9.4** (SAST) + test hồi quy an toàn.

## Kết quả tổng quan

| Kiểm tra | Kết quả |
|---|---|
| Bandit HIGH/MEDIUM | **0 issue** (sau khi vá) |
| Unit test an toàn | **218/218 PASS** (gồm 11 test security mới) |
| yaml | chỉ `yaml.safe_load` (engine.py) — không có `yaml.load` |
| subprocess | 100% list-argv, **0** `shell=True`, `os.system`, `eval`, `exec`, `pickle` |
| Network egress | chỉ 2 URL HTTPS hằng số (speed test Cloudflare, IP check) — response chỉ đọc, không eval |
| Dữ liệu user vào lệnh hệ thống | DNS IP bắt buộc strict IPv4/IPv6; description PowerShell được escape; cron line được quote |

## Lỗ hổng đã vá trong đợt này

### 1. PowerShell injection — `cleaner/restore_point.py` (HIGH)
`Checkpoint-Computer -Description '{description}'`: một `'` trong
description (API công khai) phá vỡ string literal của PowerShell → chạy
lệnh tùy ý. **Vá:** `sanitize_ps_string()` — nhân đôi `'` (escape PS),
loại backtick, vô hiệu `$(...)`, cắt ký tự điều khiển/newline. Payload
`x'; Remove-Item C:\Users -Recurse; '` giờ chỉ là văn bản câm trong mô tả.

### 2. DNS value không được kiểm tra — `network/dns.py` (MEDIUM)
`set_dns(primary, secondary)` đưa giá trị thẳng vào `netsh` argv (không
inject shell được, nhưng có thể đổi ngữ nghĩa netsh: `static`, `dhcp`,
`index=...`) và `restore_dns()` áp dụng `dns_backup.json` (file do user
ghi) mà không kiểm tra. **Vá:** `_valid_ip()` — strict IPv4/IPv6, bắt
buộc dạng canonical, cấm whitespace (`"1.1.1.1\n"`, `"1.1.1.1 index=2"`,
`"008.8.8.8"` đều bị từ chối TRƯỚC khi gọi netsh). Backup hỏng → từ chối
áp dụng, báo rõ.

### 3. Cron line không quote — `cleaner/scheduler.py` (MEDIUM)
Thư mục cài chứa dấu cách làm cron line chạy sai token (cron chạy qua
`/bin/sh`). **Vá:** quote đầy đủ interpreter + script + log path.

### 4. `chmod 0o666` trên mọi platform — `cleaner/sysclean.py` (HIGH bandit)
Trick xóa file read-only chỉ cần trên Windows; trên POSIX mask quá rộng.
**Vá:** `0o666` chỉ trên `os.name == "nt"`, POSIX dùng `0o200`, file bị
xóa ngay dòng kế tiếp nên mask không tồn tại lâu.

### 5. Dependency security floor — `requirements.txt`
- `pillow >= 10.3.0` — vá CVE-2023-50447 (ImageMath code execution),
  CVE-2023-44271 (ImagePath overflow). Hiện cài 12.3.0.
- `pyyaml >= 6.0.1` — thế hệ an toàn sau CVE-2020-14343; code chỉ dùng
  `safe_load`.
- `psutil >= 5.9.8`, `customtkinter >= 5.2.2` — bản ổn định hiện hành.

### 6. False positive đã ghi chú có căn cứ (`# nosec`)
`urlopen` (URL HTTPS hằng số), so sánh `"0.0.0.0"` (không bind socket),
`/tmp` & `/var/tmp` (scan root chỉ đọc), `input()` confirm (không phải
SQL). Mỗi chỗ có lý do ngay trên dòng.

## RanhroomId an toàn có sẵn (giữ nguyên, đã kiểm tra lại)

- **Protected paths/processes**: `realpath` chống symlink, fail-closed,
  chặn kill `System`/`csrss`/`lsass`..., chặn quét `System32`/`WinSxS`/
  `Installer`/`Program Files` (safety/protected.py).
- **Quarantine**: ghi recovery record + fsync TRƯỚC khi di chuyển file,
  khóa RMW đa luồng + đa tiến trình (flock/msvcrt), index hỏng → từ chối
  ghi đè; `_safe_stored` giới hạn xóa trong quarantine root; `restore`
  từ chối đích protected (SH-3); `delete_permanent` không ra ngoài root.
- **Kill**: confirm trước force-kill, PID-reuse guard (snapshot tên trước,
  kiểm tra sau kill), process con protected bị bỏ qua khi kill tree.
- **Auto-clean**: hardcode `permanent=False` — lịch tự động không bao giờ
  xóa vĩnh viễn.
- **CLI**: kill/restore/delete có confirm, `--yes` phải tự khai.

## Cách chạy lại audit

```bash
pip install bandit pyflakes
bandit -r cleaner core network ui safety main.py auto_clean.py -q -f json
python3 -m unittest tests.test_security_hardening   # 11 test an toàn
xvfb-run -a python3 tests/verify_all.py             # 46+ checks all-in-one
```

## Việc còn lại (khuyến nghị)

- Ký exe khi đóng gói PyInstaller (SmartScreen).
- Cân nhắc thêm `--json` cho bandit vào CI nếu đưa dự án lên git host.
