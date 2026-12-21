# Theo dõi bình chọn Làn Sóng Xanh 2026

Tool theo dõi số vote công khai tại <https://lansongxanh.1vote.vn/> cho 2 hạng mục **Nam** và **Nữ ca sĩ/rapper được yêu thích nhất (vòng 1)**. Tool làm 4 việc: lưu snapshot định kỳ (mặc định 5 phút, đổi được ở `/admin`), thống kê vote tăng theo giờ và theo ngày, quy đổi ra tiền (giá trị ước tính), và tính chi phí để vượt đối thủ hoặc vào Top 10.

> Tool **chỉ đọc** dữ liệu công khai. Tool không vote, không đăng nhập, không tạo tài khoản.
> Lưu ý: Điều khoản sử dụng của Eventista (mục (i)) cấm tải nội dung bằng công cụ tự động. Bạn đã chọn chấp nhận rủi ro này. Tool chỉ gửi 2 request mỗi chu kỳ (mặc định 5 phút).

Yêu cầu gốc của dự án nằm ở [docs/yeu-cau.md](docs/yeu-cau.md).

## Nguồn dữ liệu (kết quả khảo sát)

| Endpoint (`https://eventista-platform-api.1vote.vn`) | Dùng để |
|---|---|
| `GET /v2/tenants/nIm2rm/events` | Lấy giờ mở và đóng cổng, tên hạng mục |
| `GET /v2/tenants/nIm2rm/events/{eventId}/vote-trends?limit=500` | Lấy hạng, tên và tổng vote (`totalVotes`) của từng nghệ sĩ |

- Hạng mục Nam: `EVENT_WigVk` (75 nghệ sĩ). Hạng mục Nữ: `EVENT_jufqd` (27 nghệ sĩ).
- Phải truyền `limit`, nếu không API chỉ trả 50 người đầu.
- Không cần đăng nhập.
- Cổng mở 20:00 ngày 17/12/2026 và đóng 00:00 ngày 26/12/2026 (giờ Việt Nam).
- **Giá gói vote không công khai** (phải đăng nhập mới xem được), nên bạn tự điền vào `config.yaml`.

## Cấu trúc

```
main.py             Chạy web dashboard + collector nền (1 lệnh)
collect.py          Chạy riêng collector (không có web)
config.yaml         Cấu hình: hạng mục, chu kỳ, kho lưu trữ, BẢNG GIÁ GÓI VOTE
lsx/api.py          Gọi API, tự thử lại khi lỗi mạng
lsx/storage.py      Lưu trữ: SQLite (local) hoặc Google Sheets (Render)
lsx/collector.py    Vòng lặp theo chu kỳ, ghi log, đánh dấu lượt lỗi
lsx/stats.py        Thống kê: vote tăng, theo giờ/ngày, trung bình, giờ cao điểm, khoảng cách
lsx/money.py        Quy ra tiền, tổ hợp gói rẻ nhất, dự báo đến hạn
lsx/service.py      Giữ dữ liệu trong RAM, tính sẵn thống kê, chạy collector nền
lsx/web.py          Web FastAPI: trang dashboard + API JSON
templates/          Giao diện (Jinja2)
static/             CSS, JS, Chart.js
scripts/            Tạo monitor UptimeRobot
render.yaml         Cấu hình deploy Render
```

## Cài đặt (chạy trên máy)

Cần Python 3.11 trở lên.

```bash
pip install -r requirements.txt
```

## Chạy trên máy (lưu vào SQLite)

```bash
python main.py        # mở http://127.0.0.1:8030
```

Lệnh này chạy **web dashboard và collector nền trong cùng một tiến trình**. Dữ liệu được giữ trong RAM, nên trang mở gần như tức thì. Server chỉ đọc lại kho dữ liệu sau mỗi lượt thu thập.

- `python collect.py --once`: lấy 1 snapshot ngay rồi thoát (dùng để thử).
- `python collect.py`: chỉ chạy collector, không có web. Khi đó đặt `RUN_COLLECTOR=0` cho web để không có 2 collector chạy cùng lúc.
- Collector tự chờ đến 10 phút trước giờ mở cổng mới bắt đầu ghi, và dừng ghi sau khi đóng cổng 60 phút.
- Dữ liệu lưu ở `data/lsx.db`. Log lưu ở `logs/collector.log`.

## Cấu hình `.env` (link Google Sheet, mật khẩu)

Thông tin riêng **không** nằm trong code mà để ở file `.env` (đã nằm trong `.gitignore`):

```bash
cp .env.example .env    # rồi mở .env điền giá trị
```

| Biến | Ý nghĩa |
|---|---|
| `STORAGE` | `sqlite` (lưu trong máy) hoặc `gsheets` (lưu lên Google Sheets) |
| `GSHEET_URL` | Link Google Sheet, dán nguyên link hoặc chỉ ID |
| `GOOGLE_APPLICATION_CREDENTIALS` | Đường dẫn file service account |
| `APP_PASSWORD` | Mật khẩu vào dashboard (để trống thì không hỏi) |
| `ADMIN_PASSWORD` | Mật khẩu trang `/admin` (để trống thì `/admin` bị khoá) |

Biến môi trường đặt sẵn trên máy, hoặc trên Render, sẽ được ưu tiên hơn file `.env`.

## Điền bảng giá gói vote

Đăng nhập trang bình chọn, xem các gói, rồi sửa `config.yaml`:

```yaml
pricing:
  packages:
    - {name: "Gói 10 vote", votes: 10, price: 10000}
    - {name: "Gói 100 vote", votes: 100, price: 90000}
```

Bạn cũng có thể sửa trên dashboard (tab **Máy tính chi phí**). Bản sửa trên giao diện chỉ lưu trên trình duyệt đang dùng.

## Deploy lên Render (miễn phí, chạy 24/7)

Trên Render chỉ có 1 Web Service, lệnh khởi động là `python main.py`, chạy cả collector lẫn dashboard. Dữ liệu ghi vào **Google Sheets** vì ổ đĩa của gói Free bị xoá mỗi lần khởi động lại.

1. **Google Sheet**: share quyền *Editor* cho email service account (`client_email` trong `service_account.json`). Tool tự tạo các tab `candidates`, `runs`, `meta`, `votes_*`, `rank_*`.
2. **Đưa code lên GitHub** (repo private). File `service_account.json` đã nằm trong `.gitignore`. **Tuyệt đối không commit file này.**
3. Trên Render chọn **New → Blueprint**, chọn repo. Render đọc `render.yaml` (region Singapore, gói Free) và hỏi bạn các giá trị:
   - `GSHEET_URL`: link của sheet ở bước 1. Render không đọc file `.env`, nên phải nhập giá trị này tại đây.
   - `APP_PASSWORD`: mật khẩu vào dashboard. Để trống thì ai có link cũng xem được.
   - `ADMIN_PASSWORD`: mật khẩu trang `/admin`. Để trống thì không ai vào được `/admin`.
4. **Khoá service account**, chọn **một** trong hai cách:
   - **Cách dễ**: vào Environment, đặt biến `GOOGLE_SERVICE_ACCOUNT_JSON` bằng **toàn bộ nội dung** file `service_account.json`.
   - Hoặc vào **Environment → Secret Files → Add**, đặt tên file **đúng** là `service_account.json` rồi dán nội dung file vào. Render đặt file ở `/etc/secrets/service_account.json`.

   Nếu thiếu khoá, trang dashboard và `/api/health` sẽ báo lỗi "Không tìm thấy khoá service account…". Collector tự thử lại mỗi phút, không bị crash.
5. **Chống ngủ bằng UptimeRobot**: gói Free sẽ ngủ sau 15 phút không có truy cập, và lúc đó collector cũng dừng. UptimeRobot sẽ gọi vào `https://<tên-service>.onrender.com/api/health` mỗi 5 phút để giữ service thức. Endpoint này không cần mật khẩu, và trả về trạng thái collector cùng lượt thu thập thành công gần nhất. Có 2 cách tạo monitor:
   - **Tự động**: trong `.env`, điền `UPTIMEROBOT_API_KEY` (lấy ở UptimeRobot → *Integrations & API* → *Main API Key*) và `APP_URL` (URL service trên Render), rồi chạy:
     ```bash
     python scripts/setup_uptimerobot.py --dry-run   # kiểm tra trước
     python scripts/setup_uptimerobot.py             # tạo monitor
     ```
     Script kiểm tra URL health, không tạo trùng nếu monitor đã có, đặt chu kỳ 5 phút.
   - **Thủ công**: trong UptimeRobot chọn *New monitor*, loại **HTTP(s)**, nhập URL ở trên, chu kỳ **5 phút**.

   Monitor này chỉ cho biết dashboard còn sống. Để biết collector có ghi đều không, xem tab *Tình trạng thu thập* trên dashboard.
6. Kiểm tra: mở tab **Logs** trên Render, mỗi 5 phút phải có dòng kiểu `[EVENT_WigVk] ... 75 nghệ sĩ, tổng ... vote`. Nếu thấy lỗi 403 hoặc timeout liên tục thì có thể 1VOTE chặn IP của Render. Khi đó chuyển sang chạy collector trên máy (xem phần dưới).

Gói Free có 750 giờ mỗi tháng, đủ cho 1 service chạy 24/7. Khi Render khởi động lại service, vài snapshot có thể bị lỡ. Các khoảng đó được đánh dấu "mất dữ liệu" chứ không bị tính là 0 vote.

## Chạy 24/7 trên máy Windows (phương án dự phòng)

- Dùng **Task Scheduler**: tạo task với trigger *At startup*, action là `python C:\...\lsx-2026\main.py`, start in là thư mục dự án. Tick *Restart if the task fails*.
- Tắt chế độ ngủ của máy: Settings → Power → *Sleep: Never*.
- Muốn dashboard trên máy cũng đọc chung dữ liệu với Render thì chạy với `STORAGE=gsheets`.

## Dùng dashboard

- **Navbar** trên cùng có 2 tab: **Nghệ sĩ Nữ** và **Nghệ sĩ Nam**. Chọn tab nào thì dashboard hiển thị hạng mục đó.
- Hạng mục **Nam** có 75 nghệ sĩ, nên mặc định dashboard chỉ hiện **Top 20**. Nghệ sĩ làm mốc luôn được hiện, kể cả khi đứng ngoài Top 20. Bấm **Hiện đủ 75 nghệ sĩ** để xem hết; lựa chọn này được nhớ trên trình duyệt. Hệ thống vẫn theo dõi và lưu đủ 75 người, tổng cộng và thứ hạng vẫn tính trên đủ 75 người. Ô chọn nghệ sĩ làm mốc, Máy tính chi phí và biểu đồ so sánh vẫn có đủ 75 người. Đổi số này ở `display_limit` trong `config.yaml`; hạng mục không ghi ở đó thì hiện đủ.
- **Nghệ sĩ làm mốc so sánh** (ô chọn ngay dưới tiêu đề): mặc định là **LYHAN** (đổi mặc định ở `baseline_artist` trong `config.yaml`). Có thể chọn bất kỳ nghệ sĩ nào. Mỗi hạng mục nhớ mốc riêng, kể cả khi chuyển qua lại trên navbar.
- Tab **So sánh với &lt;mốc&gt;** gồm:
  - Hạng của mốc, khoảng cách tới Top 1, tới người ngay trên, tới người ngay dưới, so với mốc Top 10.
  - Bảng chênh lệch vote giữa mốc và từng nghệ sĩ khác: **▲ +số màu xanh** nghĩa là nghệ sĩ đó đang **hơn** mốc, **▼ −số màu đỏ** nghĩa là đang **kém** mốc. Ngay sau cột chênh lệch là 2 cột:
    - **Tăng trong N giây**: số vote tăng trong N giây gần nhất, hiện dạng **+số** màu xanh.
    - **Tốc độ (vote/giây)**: số vote tăng chia cho số giây.

    N do admin đặt mặc định ở `/admin`. Người xem có thể đổi riêng trong ô **Tăng trong** (giây/phút/giờ), giá trị đó lưu trên trình duyệt của họ; bấm ↺ để quay về mặc định. Nếu N ngắn hơn chu kỳ lấy dữ liệu (ví dụ chọn 10 giây nhưng hệ thống lấy số mỗi 5 phút), số hiển thị là vote tăng giữa 2 lần lấy số gần nhất, và có ghi chú dưới bảng.
  - Bảng còn có khoảng cách thay đổi trong 1 giờ qua, và dự kiến sau bao nhiêu giờ thì bắt kịp nhau (theo ô **Dự báo theo (giờ gần nhất)**).
  - Biểu đồ chênh lệch.
- Tab **Theo giờ / ngày**: người xem tự chọn **Gộp mỗi** bao lâu (giây/phút/giờ/ngày, có nút chọn nhanh 30 giây, 5 phút, 15 phút, 1 giờ, 6 giờ, 1 ngày) và **Xem trong** bao lâu gần nhất (để trống thì xem toàn bộ). Không gộp nhỏ hơn chu kỳ lấy dữ liệu được; nếu chọn nhỏ hơn, hệ thống tự dùng chu kỳ và báo lại.
- Mọi mốc thời gian để xem đều do người xem tự chỉnh, chỉ riêng **chu kỳ lấy số từ trang bình chọn** là do admin quyết định ở `/admin`.
- Máy tính chi phí và biểu đồ so sánh nghệ sĩ mặc định chọn sẵn nghệ sĩ làm mốc.
- Footer ghi nhà tài trợ, sửa ở mục `footer` trong `config.yaml`.

## Trang quản trị `/admin` (đổi chu kỳ cập nhật)

Mặc định hệ thống lấy số vote **mỗi 60 giây** (`poll_interval_seconds` trong `config.yaml`), cột "Tăng trong" mặc định cũng là 60 giây (`gain_window_seconds`). Nếu trước đó bạn đã lưu chu kỳ khác ở `/admin` thì giá trị đã lưu được giữ nguyên. Dữ liệu cũ lấy theo chu kỳ khác không bị báo nhầm là mất dữ liệu, vì hệ thống tự nhận ra chu kỳ cũ từ chính dữ liệu. Muốn đổi thì vào `https://<địa-chỉ>/admin`, đăng nhập bằng `ADMIN_PASSWORD` (tên đăng nhập gõ gì cũng được), chọn số giây hoặc số phút rồi bấm **Lưu**.

- Chu kỳ mới có hiệu lực **ngay**, không cần khởi động lại. Chu kỳ được lưu vào sheet, nên deploy lại cũng không mất.
- Chu kỳ cho phép từ **10 giây đến 60 phút**.
- Cũng trong `/admin`, đặt được giá trị mặc định cho cột **Tăng trong N giây** trên dashboard.
- Khi bạn gõ số, trang tính luôn tác động lên giới hạn Google Sheets và cảnh báo nếu chu kỳ quá ngắn:
  - **Lượt ghi**: Google cho khoảng **60 lượt ghi mỗi phút** cho mỗi service account. Mỗi lượt thu thập ghi 6 request (2 hạng mục × 3), nên 30 giây là 12 lượt/phút và 10 giây là 36 lượt/phút, vẫn dưới giới hạn.
  - **Số ô**: mỗi file tối đa **10 triệu ô**. Mỗi lượt thêm khoảng 220 ô. Chạy 30 giây suốt 8 ngày sẽ thêm khoảng 5 triệu ô. Chạy 10 giây thì sẽ **vượt** giới hạn nếu còn nhiều ngày, nên trang sẽ chặn không cho lưu. Gần lúc đóng cổng thì mới dùng được 10 giây.
  - **Chặn IP**: gọi 1VOTE quá dày làm tăng nguy cơ bị chặn. Ngưỡng an toàn chỉnh được ở `/admin`, mặc định **60 giây**: chu kỳ từ ngưỡng trở lên là "An toàn", ngắn hơn ngưỡng là "Cảnh báo", ngắn hơn một nửa ngưỡng là "Rủi ro cao". Ngưỡng chỉ để cảnh báo, không chặn việc lưu chu kỳ.
  - **RAM**: gói Free trên Render chỉ có 512 MB.
- Trang cũng gợi ý chu kỳ ngắn nhất nên dùng và giữ lịch sử các lần đổi. Đề xuất: **1–2 phút** trong lúc cao điểm, **5 phút** cho ngày thường.
- Người xem dashboard **không** tốn lượt đọc sheet, vì dữ liệu được giữ trong RAM. Dashboard tự làm mới theo chu kỳ, nhanh nhất 15 giây một lần.

## Tab báo cáo trên Google Sheets (cho người làm data)

Khi lưu bằng Google Sheets, hệ thống tự tạo thêm 2 tab **Báo cáo Nữ** và **Báo cáo Nam** (đổi tên ở mục `report.sheets` trong `config.yaml`). Mỗi tab có:

- Bảng xếp hạng dùng **tên nghệ sĩ**: hạng, tổng vote, % hạng mục, tăng 1 phút / 1 giờ / 24 giờ, giá trị tiền ước tính, và dòng **TỔNG CỘNG**.
- Biểu đồ cột tổng vote hiện tại, và biểu đồ đường Top 10 theo giờ.
- Bảng **tổng vote theo giờ**: mỗi nghệ sĩ một cột, lấy giá trị ở lần lấy số cuối cùng của mỗi giờ.

Tab báo cáo tự cập nhật sau mỗi lượt lấy số, chỉ tốn 1 lượt ghi. Hệ thống **không đọc lại** các tab này, nên người xem có sửa hay xoá tab cũng không ảnh hưởng tới dữ liệu gốc (`votes_*`, `rank_*`, `candidates`, `runs`, `meta`); lượt sau hệ thống sẽ tự ghi đè hoặc tạo lại. Trong `/admin` có nút **Cập nhật báo cáo ngay**. Tắt tính năng này bằng `report.enabled: false`.

Tiền được tính theo gói rẻ nhất/vote trong `pricing.packages`. Hiện tại có gói **10 vote = 3.000 đ**, tức 300 đ/vote, mỗi tài khoản mua tối đa 5 lượt. Đây là **giá trị ước tính** vì có vote miễn phí.

## Tốc độ khởi động (đọc Google Sheet)

Sau mỗi lần deploy hoặc khởi động lại, app đọc lại toàn bộ dữ liệu từ sheet **một lần**. Sau đó dữ liệu nằm trong RAM, không đọc lại sheet nữa. Để bước này nhanh:

- Tiêu đề các tab và danh sách nghệ sĩ được đọc trong **1 request**. Số vote, nhật ký `runs` và `meta` được đọc chung trong 1 request khác.
- **Không đọc cả tab `rank_*`.** Thứ hạng của lịch sử được tính lại từ số vote: ai bằng vote thì cùng hạng. Riêng khoảng 60 dòng cuối của tab `rank_*`, trong đó có snapshot mới nhất, thì dùng **thứ hạng chính thức của 1VOTE**. Dữ liệu trong sheet giữ nguyên, các tab `rank_*` vẫn được ghi đầy đủ như cũ.
- Dữ liệu được **nạp ngầm ngay khi server khởi động**, nên người xem đầu tiên không phải chờ.

Đo trên dữ liệu thật ngày 21/12 (khoảng 463 nghìn dòng): thời gian khởi động giảm từ khoảng 7 giây xuống khoảng 4 giây. Thời gian này tăng dần theo lượng dữ liệu.

## Dashboard nhanh, không phải chờ tính toán

- **Tính sẵn ở luồng nền.** Sau mỗi lượt lấy số, server tính sẵn thống kê trên một bản sao. Trong lúc đó người xem vẫn thấy bản trước, tức chậm hơn 1 lượt trong vài giây. Tính xong mới đổi sang bản mới, nên người xem không phải chờ.
- **Chỉ tính phần mới.** Thống kê theo giờ/ngày giữ nguyên phần cũ, chỉ tính lại giờ/ngày cuối cùng. Bảng xếp hạng chỉ dùng dữ liệu gần đây (24 giờ hoặc khoảng đã chọn, cộng thêm 6 giờ dự phòng), nên không chậm dần khi lịch sử dài ra. Kết quả đã được đối chiếu với cách tính lại toàn bộ và giống hệt.
- **Nén gzip.** Dữ liệu gửi xuống trình duyệt được nén, ví dụ trang Nam từ khoảng 19 KB còn khoảng 4 KB.

## Cách tính

- **Vote tăng** = chênh lệch tổng vote giữa 2 snapshot liên tiếp. Vote tăng được tính vào giờ của snapshot sau.
- **Mất dữ liệu**: nếu 2 snapshot cách nhau hơn 1,5 × chu kỳ đang áp dụng lúc đó (mặc định 5 phút → 7,5 phút) thì khoảng đó bị đánh dấu. Giờ hoặc ngày không có snapshot nào sẽ **để trống, không tính là 0**. Tab *Tình trạng thu thập* liệt kê các khoảng mất dữ liệu và các lượt lỗi.
- **TB 1 giờ** = (vote hiện tại − vote lúc bắt đầu theo dõi) / số giờ theo dõi. **TB 1 ngày** = TB 1 giờ × 24.
- **Giờ cao điểm**: giờ có vote tăng nhiều nhất, chỉ xét những giờ đủ dữ liệu. Biểu đồ "Khung giờ cao điểm" là trung bình theo khung giờ 0–23h.
- **Quy ra tiền (giá trị ước tính)**: vote tăng × giá mỗi vote. Mức thấp tính theo gói rẻ nhất, mức cao theo gói đắt nhất. Vì có vote miễn phí trên app 1Zone, số tiền thật có thể thấp hơn.
- **Máy tính chi phí**:
  - Tốc độ tăng của mỗi nghệ sĩ lấy từ N giờ gần nhất (mặc định 6 giờ).
  - Dự báo lúc đóng cổng = vote hiện tại + tốc độ × số giờ còn lại.
  - Số vote cần thêm = mức dự báo của mốc cần vượt − mức dự báo của nghệ sĩ mình + 1, cộng thêm % dự phòng.
  - Mục tiêu "Top 10" nghĩa là phải vượt người đứng thứ 10 trong số các nghệ sĩ còn lại (tính theo dự báo).
  - Tổ hợp gói rẻ nhất được tìm bằng quy hoạch động.

## Xuất dữ liệu

Tab **Xuất dữ liệu** có các file sau:
- CSV: snapshot, theo giờ, theo ngày (mã hoá UTF-8 BOM, mở thẳng bằng Excel được).
- Excel: bảng xếp hạng từng hạng mục, số liệu theo giờ, theo ngày, nhật ký thu thập và snapshot.
