# 키보드 없이 와이파이 설정

처음 쓰는 장소에서 로봇 옆 QR을 폰으로 찍어 와이파이를 설정하는 기능입니다. 인터넷, Tailscale,
안드로이드 앱이 없어도 됩니다.

> **보드와 갤럭시 S24 Ultra 1대로 확인했습니다(2026-12-30).** 로봇 AP로 운동 화면 열기, 폰에서 와이파이를 골라
> 약 7초 만에 연결하기, 연결 실패 뒤 AP 복귀를 봤습니다. 2027-01-01에는 재부팅 뒤 저장된 와이파이에 저절로
> 붙었습니다. 카메라 앱으로 QR 찍기와 아이폰은 아직입니다(9절).

## 1. 동작

1. 부팅 후 45초 동안 저장된 와이파이를 기다립니다. 접속이 진행 중이면 30초까지 더 기다립니다.
2. 연결되지 않으면 `HealthBot-Setup` AP를 켜고 `http://10.42.0.1:8088/`에 설정 화면을 엽니다.
3. 폰으로 QR 1(와이파이)과 QR 2(설정 화면)를 차례로 찍습니다.
4. 두 길 중 하나를 고릅니다.
   - **와이파이 설정**: 목록에서 고르고 비밀번호를 입력해 승인합니다. 로봇이 AP를 내리고 접속합니다.
   - **이대로 사용하기**: AP에 붙은 채로 `http://10.42.0.1:8080/app` 운동 화면을 엽니다.
5. 접속에 성공하면 프로필을 저장하고 프로그램이 끝납니다. 다음 부팅부터 자동으로 연결됩니다.
6. 실패하면 새로 만든 프로필만 지우고 AP를 다시 켭니다. 폰을 다시 붙이면 화면에 이유가 나옵니다.

**AP는 자동으로 꺼지지 않습니다.** 와이파이 설정에 성공하거나 `stop` 명령을 쓸 때만 꺼집니다.

| 상황 | AP |
|---|---|
| 프로그램 오류, SIGTERM, 강제 종료 | 켜진 채로 남음. 설정 화면은 프로그램이 다시 떠야 열림 |
| 같은 부팅에서 `run`이나 `ap`를 다시 실행 | 기다리지 않고 바로 이어서 켬 |
| 재부팅, 전원 차단 | 꺼짐. 1번부터 다시 시작 |

정전 뒤 공유기가 로봇보다 늦게 켜지면 로봇이 AP 상태로 남습니다. 자동 복귀가 없으므로 로봇을 다시
켜거나 `stop`을 써야 합니다.

## 2. 명령

```bash
cd ~/health_care_bot
python3 provision/wifi_setup.py qr       # QR 인쇄물 만들기
python3 provision/wifi_setup.py ap       # 지금 바로 AP 켜기
python3 provision/wifi_setup.py stop     # AP를 끄고 원래 와이파이로 돌아가기
python3 provision/wifi_setup.py status   # 상태 보기
python3 provision/wifi_setup.py run      # 부팅용. 45초 기다린 뒤 AP 켜기
```

와이파이로 SSH에 접속해 `ap`를 쓰면 그 SSH가 끊깁니다. 반드시 백그라운드로 실행합니다.

```bash
setsid nohup python3 -u provision/wifi_setup.py ap > ~/wifi_setup.log 2>&1 < /dev/null &
```

AP가 켜진 뒤에는 `HealthBot-Setup`에 붙은 기기에서 `ssh arduino@10.42.0.1`로 들어가거나 `adb shell`로
`stop`을 실행합니다. 응답이 없으면 전원을 껐다 켭니다. AP 프로필은 메모리에만 있어 남지 않습니다.

## 3. QR 인쇄

`qr` 명령은 `~/.config/health_care_bot/wifi_setup_qr.html`을 만듭니다. A4 한 장에 QR 두 개와 AP
비밀번호가 들어 있습니다. PC로 복사해 브라우저에서 인쇄합니다.

```bash
scp arduino@192.168.0.50:.config/health_care_bot/wifi_setup_qr.html ~/Downloads/
```

- 비밀번호가 들어 있어 git 저장소 안에는 만들지 않습니다. 인쇄한 뒤 복사본을 지웁니다.
- AP 비밀번호는 처음 실행할 때 한 번 만들고 바꾸지 않습니다. `wifi_ap.json`을 지우면 새로 만들어지고
  QR도 다시 인쇄해야 합니다.
- QR 생성기는 웹앱의 `qrSvg()`를 파이썬으로 옮긴 것입니다. 옮기면서 원본의 오류 두 가지를 찾았습니다.
  43바이트부터 읽히지 않는 QR이 나오고, 포맷 정보 하나의 비트 순서가 거꾸로입니다. 이쪽만 고쳤고
  `web/app/index.html`은 그대로입니다. 긴 주소(Tailscale 등)로 연 앱의 QR은 안 읽힐 수 있습니다.

## 4. 성공한 뒤 앱 열기

폰을 로봇과 같은 와이파이로 바꾸고 `http://<로봇 IP>:8080/app`을 엽니다.

- 로봇의 새 IP는 접속한 뒤에 정해집니다. 그때는 폰이 AP에서 떨어져 있어 **화면으로 알려 줄 수 없습니다.**
- IP는 공유기 관리 화면의 접속 기기 목록에서 로봇의 호스트 이름(설정 화면에 나옴)으로 찾습니다. adb로 들어갈
  수 있으면 `python3 provision/wifi_setup.py status`가 마지막으로 받은 IP와 앱 주소를 보여 줍니다.
- 공유기 관리 화면에 들어갈 수 없는 장소라면 IP를 알 방법이 마땅치 않습니다. 미리 관리자에게 부탁하거나
  '이대로 사용하기'를 씁니다.
- `http://<호스트이름>.local:8080/app`은 두 번째 방법입니다. **갤럭시 S24 Ultra 크롬에서는 열리지 않았고 IP로는
  열렸습니다.**
- 카페, 학교처럼 기기끼리 통신을 막는 와이파이에서는 접속에 성공해도 앱이 열리지 않습니다.
  이때는 '이대로 사용하기'를 씁니다.
- 앱은 컨테이너가 떠 있어야 열립니다. 보드에는 부팅 자동 시작을 설치했습니다
  ([`07`](07_runbook.md) §3-5).

### 연결 실패 이유

nmcli는 시간 초과의 원인을 알려 주지 않습니다. 보드에서 비밀번호가 맞는데(WPA 완료) DHCP로 주소를 받지
못했을 때도 `종료 코드 3: Timeout expired (45 seconds)`만 나왔습니다. 그래서 실패 직후, 시험 프로필을 지우기
전에 장치 상태를 조회합니다.

| 장치 상태 | 화면 안내 |
|---|---|
| 70~90 (IP 설정 중) 또는 이유 5, 6, 15~17 | IP 주소를 받지 못함. 비밀번호 문제가 아님 |
| 60 (인증 필요) 또는 이유 7 | 비밀번호 확인 |
| 그 밖의 시간 초과 | 원인을 확인하지 못했다고 알리고 신호와 비밀번호 확인 |

이 구분은 가짜 nmcli로만 시험했습니다. 로그의 `멈춘 단계`로 실제 값을 확인해야 합니다.

## 5. 프로필과 보안

| 이름 | 내용 | 저장 위치 |
|---|---|---|
| `hb-setup` | 설정용 AP | 메모리 |
| `hb-try-*` | 접속을 시험하는 프로필 | 메모리 |
| `hb-wifi-*` | 성공한 와이파이 | 디스크 |

- 프로그램은 `hb-setup`과 `hb-try-*`만 지웁니다. 같은 SSID가 이미 저장되어 있어도 새 프로필을 만들고
  기존 것은 그대로 둡니다. 그래서 같은 와이파이를 여러 번 설정하면 `hb-wifi-*`가 쌓입니다.
- AP는 WPA2(CCMP)입니다. 비밀번호는 16자 무작위이고 `~/.config/health_care_bot/wifi_ap.json`에
  0600 권한으로 저장합니다.
- 비밀번호는 파이프로 `nmcli ... passwd-file /dev/fd/N`에 넘깁니다. `ps`, 로그, 임시 파일에 남지 않습니다.
  접속에 성공한 비밀번호는 NetworkManager가 자기 프로필에 저장합니다.
- 요청은 `10.42.0.0/24`에서 온 것만 받고 Host 헤더가 `10.42.0.1:8088`이어야 합니다. 설정 요청은
  화면에 심은 토큰, JSON 형식, Origin도 검사합니다.
- **남는 위험**: 화면은 HTTP입니다. AP 비밀번호(인쇄한 QR)를 아는 사람은 같은 AP의 통신을 엿볼 수 있고
  설정 화면과 운동 앱도 열 수 있습니다. QR은 믿을 수 있는 곳에만 붙입니다.
- 지원: WPA/WPA2, WPA3, 비밀번호 없는 와이파이, 숨은 SSID. 아이디가 필요한 기업용(802.1X), WEP,
  OWE, 로그인 페이지가 뜨는 공용 와이파이는 지원하지 않습니다.

## 6. 부팅 자동 실행 (설치 안 함)

운동 앱용 유닛은 따로 있습니다([`07`](07_runbook.md) §3-5). 둘은 서로 기다리지 않습니다.

`provision/health-care-bot-wifi.service`는 파일만 만들어 두었습니다. **설치하려면 동희 승인과 sudo
비밀번호가 필요합니다.** 9절의 실기 시험이 끝난 뒤에 설치합니다. 서비스 환경의 권한 네 가지는 2027-01-01에 모두 `yes`였습니다.

nmcli 권한은 로그인 세션에 따라 달라질 수 있습니다. SSH에서 되던 것이 systemd에서는 막힐 수 있으므로
먼저 서비스 환경에서 권한을 확인합니다.

```bash
sudo systemd-run --uid=arduino --pipe --wait nmcli general permissions
```

`network-control`, `wifi.scan`, `wifi.share.protected`, `settings.modify.system`이 모두 `yes`면 설치합니다.
`auth`나 `no`가 있으면 설치하지 말고 polkit 규칙부터 정합니다.

```bash
sudo install -m 644 provision/health-care-bot-wifi.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable health-care-bot-wifi    # 다음 부팅부터 적용
journalctl -u health-care-bot-wifi -b         # 로그
sudo systemctl disable --now health-care-bot-wifi   # 해제. AP가 켜져 있으면 stop도 실행
```

## 7. 폰에서 설정 화면이 안 열릴 때

> **결정(2026-12-30)**: 모바일 데이터를 끄라고 QR 종이에서 안내합니다. 갤럭시 S24 Ultra의 크롬에서
> 데이터가 켜져 있으면 열리지 않고, 끄면 설정 화면과 운동 화면이 열리는 것을 확인했습니다.

모바일 데이터가 켜져 있으면 폰이 인터넷 없는 와이파이 대신 LTE로 요청을 보낼 수 있습니다. adb 시험에서
기본 경로 요청은 실패했고 wlan0을 지정한 요청은 성공했습니다.

지금 쓸 수 있는 방법은 두 가지입니다. "인터넷에 연결할 수 없음" 안내에서 연결 유지를 누르거나, 모바일
데이터를 잠시 끕니다. 인쇄물에도 적었습니다.

### 캡티브 포털로 자동 해결하기 (조사만 함)

폰은 와이파이에 붙으면 `http://connectivitycheck.gstatic.com/generate_204` 같은 주소로 인터넷을 확인합니다.
로봇이 이 이름을 자기 주소로 답하고 80번 포트에서 302로 설정 화면에 보내면, 폰이 로그인 알림을 띄우고
그 창을 와이파이 쪽으로 엽니다. DNS와 80번 포트가 **둘 다** 필요합니다.

| 필요한 것 | 방법 | 권한 |
|---|---|---|
| DNS 응답 | `/etc/NetworkManager/dnsmasq-shared.d/`에 `address=/#/10.42.0.1` 파일 추가 | root로 한 번 |
| 80번 포트 (가) | systemd 유닛에 `AmbientCapabilities=CAP_NET_BIND_SERVICE` 추가. 이 서비스에만 적용 | root로 유닛 설치 |
| 80번 포트 (나) | `net.ipv4.ip_unprivileged_port_start=80`. 모든 사용자가 80번 이상을 열 수 있게 됨 | root |
| 80번 포트 (다) | nftables로 10.42.0.1:80을 8088로 넘김. AP를 켜고 끌 때 규칙도 관리해야 함 | root |
| DHCP 옵션 114 | RFC 8910, 안드로이드 11부터 지원. API 주소에 HTTPS 인증서가 필요해 맞지 않음 | root |

하게 되면 DNS 설정과 (가)를 권합니다. 바뀌는 범위가 가장 좁습니다. docker 그룹 권한으로 컨테이너를 띄워
80번을 열거나 `/etc`를 고칠 수도 있지만, sudo 승인을 우회하는 셈이라 쓰지 않습니다.

- **삼성 폰은 따로 확인해야 합니다.** 사설 IP 대역에서는 로그인 창이 뜨지 않고 공인 IP 대역으로 바꾸니
  떴다는 사용자 보고가 여러 건 있습니다. 갤럭시 S24 Ultra에서 `10.42.0.1`로 되는지 시험해야 압니다.
- 포털이 동작하면 폰이 로그인 창 안에서 화면을 엽니다. 운동 앱까지 그 창에서 잘 도는지도 봐야 합니다.
- 시스템 설정을 바꾸는 일이라 코드에 넣지 않았습니다.

참고: [Android 11 캡티브 포털](https://developer.android.com/about/versions/11/features/captive-portal),
[RFC 8910](https://www.rfc-editor.org/rfc/rfc8910.txt),
[삼성 폰 보고 1](https://github.com/tonyp7/esp32-wifi-manager/issues/57),
[보고 2](https://stackoverflow.com/questions/59588154/captive-portal-for-android-phone-did-not-pop-up)

## 8. 자동 시험

```bash
python3 -m unittest tests/test_wifi_setup.py -v
```

`tests/fake_nmcli.py`가 nmcli를 흉내 내고, 시험은 실제 프로그램을 별도 프로세스로 띄워 확인합니다.
성공, 틀린 비밀번호, DHCP 실패, 시간 초과, 접속 중 종료(SIGTERM, SIGKILL), 재시작 후 AP 유지, `stop` 복귀, 특수문자와
CP949 SSID, 기존 프로필 보존, 로그와 인자의 비밀번호 노출, 위조 요청 거부, QR 해독을 다룹니다.

## 9. 보드에서 확인할 것

가짜 nmcli는 우리가 짐작한 동작을 흉내 낼 뿐입니다. 2026-12-30과 2027-01-01에 아래를 확인했습니다.

- AP 켜기, 설정 화면, '이대로 사용하기'로 운동 화면 열기(영상 9.7장/초)
- 와이파이를 골라 승인하면 약 7초 만에 연결, 실패하면 AP 복귀
- 재부팅 뒤 저장된 와이파이에 자동 연결, 서비스 환경의 nmcli 권한

아래는 아직 **미확인**입니다.

- 특수문자와 앞뒤 공백이 있는 비밀번호
- 틀린 비밀번호를 NetworkManager가 어떤 문구로, 몇 초 만에 알려 주는지. 문구가 다르면 이유가 두루뭉술하게 나옴
- 폰 카메라 앱으로 QR 찍기, 아이폰
- SSH 세션이 끝난 뒤에도 nmcli 권한이 유지되는지
- DHCP 실패를 비밀번호 문제와 구분해 알려 주는지 (4절)

시험 순서는 다음과 같습니다. USB(adb)를 연결해 두면 AP 상태에서도 로그를 볼 수 있습니다.
adb로 들어가면 먼저 `whoami`를 확인하고, `arduino`가 아니면 `su - arduino`로 바꿉니다.

```bash
# 1. 권한이 SSH 종료 뒤에도 남는지. 접속을 끊고 40초 뒤 다시 들어가 확인. 네 항목이 yes가 아니면 중단
ssh arduino@192.168.0.50 'setsid nohup sh -c "sleep 20; nmcli general permissions" > ~/perm.txt 2>&1 < /dev/null &'
sleep 40; ssh arduino@192.168.0.50 'grep -E "network-control|wifi.scan|share.protected|modify.system" ~/perm.txt'

# 2. 보드에서: 현재 프로필 기록, QR 만들기
cd ~/health_care_bot
nmcli -f NAME,UUID,AUTOCONNECT connection show | tee ~/nm_before.txt
python3 provision/wifi_setup.py qr

# 3. AP 켜기(SSH가 끊긴다)
setsid nohup python3 -u provision/wifi_setup.py ap > ~/wifi_setup.log 2>&1 < /dev/null &

# 4. adb shell 또는 ssh arduino@10.42.0.1 에서: 상태, 설정 화면
python3 ~/health_care_bot/provision/wifi_setup.py status
curl -s -o /dev/null -w '%{http_code}\n' http://10.42.0.1:8088/      # 200

# 5. 폰: QR 1, QR 2 → '이대로 사용하기' → 운동 화면
# 6. 폰: 일부러 틀린 비밀번호 승인 → AP가 돌아오고 이유가 나오는지, 몇 초 걸리는지
grep 연결 ~/wifi_setup.log

# 7. 끄기: 원래 와이파이로 돌아오는지
python3 ~/health_care_bot/provision/wifi_setup.py stop

# 8. 3번을 다시 실행하고 폰에서 맞는 비밀번호로 승인. 새 IP로 접속해 확인
nmcli -f NAME,UUID,AUTOCONNECT,FILENAME connection show     # hb-wifi-*가 /etc 아래, 기존 프로필 그대로
cat ~/.config/health_care_bot/wifi_last.json

# 9. 강제 종료 후 AP 유지: 3번을 다시 실행한 뒤 adb에서
pkill -9 -f 'wifi_setup.py ap'; nmcli device status          # hb-setup이 남아 있어야 함
setsid nohup python3 -u ~/health_care_bot/provision/wifi_setup.py run > ~/wifi_setup.log 2>&1 < /dev/null &
python3 ~/health_care_bot/provision/wifi_setup.py stop

# 10. 재부팅 후 자동 연결
```
