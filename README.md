# Bot Supertrend H1 (FX + Crypto) chạy bằng GitHub Actions: miễn phí, không cần máy chủ

GitHub tự chạy bot **mỗi giờ, cả tuần**. Mỗi lần chạy, bot làm 4 việc:

1. Lấy dữ liệu:
   - **FX:** tải 7 cặp USD từ Yahoo Finance rồi tự tính ra đủ 28 cặp. Cuối tuần FX đóng cửa nên bot tự bỏ qua phần này.
   - **Crypto:** tải nến H1 của các coin so với USDT từ Binance (mặc định BTC, ETH, BNB, SOL, XRP, DOGE, ADA, LINK). Crypto chạy 24/7.
2. Tính Supertrend (10, 3) trên khung H1.
3. Nếu nến H1 vừa đóng có cặp hoặc coin **đổi màu**, và màu mới **cùng chiều với Supertrend H4**, bot **nhắn Telegram** cho bạn. FX và crypto được báo thành 2 tin riêng.
   - H1 sang xanh mà H4 đang xanh, hoặc H1 sang đỏ mà H4 đang đỏ, thì bot báo.
   - H1 đổi màu ngược chiều H4 thì bot bỏ qua và chỉ ghi vào nhật ký chạy.
   - Nến H4 được gộp từ nến H1, theo cùng mốc giờ với TradingView:
     - FX: bắt đầu lúc 17:00 giờ New York, tức 05:00 sáng giờ VN vào mùa đông.
     - Crypto: bắt đầu lúc 00:00 UTC, tức 07:00 giờ VN.
4. Lưu lại nến đã báo, để lần sau không báo trùng.

Bạn không cần bật máy tính, không cần thuê VPS. Cài một lần (khoảng 10 phút, nên làm trên máy tính) là xong.

---

## Bước 1: Tạo bot Telegram

Trên Telegram, nhắn cho `@BotFather` → gõ `/newbot` → đặt tên → BotFather gửi lại **token**, dạng `123456789:AA...`. Hãy giữ token này bí mật.

Sau đó mở bot vừa tạo và **nhắn `/start`** cho nó. Bước 4 cần tin nhắn này để lấy chat ID.

## Bước 2: Tạo repo GitHub (chọn **Private**)

1. Vào github.com → **New repository** → đặt tên, ví dụ `fx-supertrend` → chọn **Private** → **Create repository**.
2. Bấm **uploading an existing file** (hoặc **Add file → Upload files**), rồi kéo thả **toàn bộ nội dung** thư mục này vào, kể cả thư mục `.github`. Sau đó bấm **Commit changes**.

> Thư mục `.github` có thể bị ẩn trên máy. Trên Mac, bấm `Cmd + Shift + .` để hiện file ẩn. Trên Windows: View → Hidden items.
> Nếu vẫn không tải lên được, hãy tạo file bằng tay: **Add file → Create new file**, gõ tên `.github/workflows/fx-supertrend.yml`, dán nội dung file đó vào, rồi bấm **Commit**.

Sau khi tải lên, repo phải có: `run_once.py`, `fx_engine.py`, `crypto.py`, `requirements.txt` và `.github/workflows/fx-supertrend.yml`.

**Vì sao nên chọn Private?** Repo public sẽ bị GitHub tự tắt lịch chạy nếu 60 ngày không có hoạt động gì, còn repo private thì không. Repo private dùng phút miễn phí của tài khoản (gói Free có 2.000 phút mỗi tháng). Bot chạy khoảng 720 lần một tháng (mỗi giờ, cả tuần), mỗi lần được tính 1–2 phút, tức 720–1.440 phút, vẫn nằm trong mức miễn phí. Nếu sau này thêm workflow khác, hãy xem mục Settings → Billing để kiểm tra số phút còn lại.

## Bước 3: Thêm token vào GitHub

Trong repo → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**:

| Name | Secret |
|---|---|
| `TELEGRAM_BOT_TOKEN` | token lấy ở bước 1 |

## Bước 4: Lấy chat ID

1. Vào tab **Actions** của repo. Nếu GitHub hỏi thì bấm bật Actions.
2. Chọn **Supertrend H1 (FX + Crypto)** ở cột trái → **Run workflow** → ở ô mode chọn **chat_id** → **Run workflow**.
3. Khoảng 1 phút sau, bot nhắn lại cho bạn trên Telegram: "Chat ID của bạn là …".
4. Thêm một secret nữa giống bước 3:

| Name | Secret |
|---|---|
| `TELEGRAM_CHAT_ID` | số chat ID vừa nhận. Nhiều chat thì cách nhau bằng dấu phẩy |

Muốn bot báo vào group: thêm bot vào group, gõ `/start` trong group, rồi chạy lại chế độ chat_id. ID của group bắt đầu bằng `-100`.

## Bước 5: Chạy thử

**Actions → Supertrend H1 (FX + Crypto) → Run workflow → status**. Bot sẽ gửi 2 tin về Telegram: bảng FX và bảng crypto. Mỗi bảng chia theo màu H1 và H4: cùng xanh, cùng đỏ, hoặc ngược chiều.

Thấy tin nhắn đó là xong. Từ giờ bot tự chạy mỗi giờ và chỉ nhắn khi có cặp đổi màu.

---

## Tùy chỉnh (không bắt buộc)

Vào **Settings → Secrets and variables → Actions → tab Variables → New repository variable**:

| Name | Mặc định | Ý nghĩa |
|---|---|---|
| `ATR_PERIOD` | 10 | Chu kỳ ATR, nên để giống TradingView của bạn |
| `MULTIPLIER` | 3 | Hệ số Supertrend (Factor trên TradingView), ví dụ `2` |
| `H4_FILTER` | true | `false` = báo mọi lần H1 đổi màu, không cần cùng chiều H4 |
| `H4_MODE` | live | `live`: so với H4 tính cả nến H4 đang chạy, giống nhìn TradingView khung H4 lúc nhận tin. `closed`: chỉ dùng nến H4 đã đóng, chắc chắn hơn nhưng chậm hơn |
| `H4_ATR_PERIOD`, `H4_MULTIPLIER` | giống H1 | Chỉ đặt nếu khung H4 dùng thông số khác |
| `PAIRS` | (cả 28 cặp) | Chỉ theo dõi một số cặp FX, ví dụ `EURUSD,GBPJPY,AUDCAD` |
| `FX_ENABLED` | true | `false` = tắt phần FX, chỉ chạy crypto |
| `CRYPTO` | BTC,ETH,BNB,SOL,XRP,DOGE,ADA,LINK | Danh sách coin, ví dụ `BTC,ETH,SOL,PEPE`. Ghi `off` để tắt crypto |
| `CRYPTO_QUOTE` | USDT | Đồng định giá trên Binance, ví dụ `USDC`, `FDUSD` |
| `NOTIFY_NO_SIGNAL` | false | `true` = giờ nào không có tín hiệu cũng nhắn |
| `SHOW_STRENGTH` | true | Kèm dòng lực tiền tệ 24h |
| `MAX_SIGNAL_AGE_HOURS` | 3 | Không báo tín hiệu cũ hơn số giờ này |
| `DISPLAY_TZ` | Asia/Ho_Chi_Minh | Múi giờ hiển thị trong tin nhắn |

## Những điều cần biết

- **GitHub có thể chạy trễ vài phút** so với lịch, và lúc quá tải có thể bỏ qua một lượt. Lượt sau bot sẽ báo bù các tín hiệu bị lỡ, miễn là chúng chưa quá 3 giờ.
- **Các lệnh `/check`, `/status` gõ trong Telegram sẽ không có tác dụng**, vì không có máy nào chạy liên tục để nghe lệnh. Muốn xem bảng 28 cặp thì vào **Actions → Run workflow → status**. Cách này làm được cả trên trình duyệt điện thoại.
- **Nguồn dữ liệu crypto:**
  - Bot lấy nến từ Binance qua `data-api.binance.vision`, địa chỉ Binance dành riêng cho dữ liệu thị trường. Địa chỉ `api.binance.com` thì chặn IP Mỹ, mà máy của GitHub thường ở Mỹ.
  - Nếu Binance vẫn không trả dữ liệu cho coin nào, bot tự lấy giá của coin đó từ Yahoo (cặp `…USD`) và ghi chú trong tin nhắn. Coin mới hoặc ít người giao dịch có thể không có trên Yahoo.
- **Nếu không lấy được dữ liệu** (Yahoo hay Binance chặn), bot nhắn "⚠️ FX: …" hoặc "⚠️ Crypto: …" một lần, tự thử lại mỗi giờ, và nhắn khi lấy lại được. FX lỗi không ảnh hưởng tới crypto, và ngược lại.
- **Nếu một lần chạy bị lỗi đỏ** (ví dụ sai token hoặc sai chat ID), GitHub sẽ gửi email báo cho bạn. Bấm vào lần chạy đó để xem lỗi ghi gì.
- **Cặp chéo:** High/Low của 21 cặp không có USD được ước tính theo giá mỗi 5 phút, nên đôi khi bot báo lệch 1 nến so với TradingView.

## Các file

- `run_once.py`: chạy một lần (báo đổi màu / gửi bảng / lấy chat ID) rồi thoát
- `fx_engine.py`: tải dữ liệu FX, dựng 28 cặp, tính Supertrend
- `crypto.py`: tải nến H1 crypto (Binance, dự phòng Yahoo)
- `.github/workflows/fx-supertrend.yml`: lịch chạy của GitHub
- `requirements.txt`: thư viện Python
