Viết cho tôi tool theo dõi số liệu bình chọn tại https://lansongxanh.1vote.vn/
(giải Làn Sóng Xanh 2026, nền tảng 1VOTE).

BƯỚC 1: KHẢO SÁT (làm xong báo lại tôi rồi mới code tiếp)
- Trang render bằng JavaScript. Dùng Playwright mở trang, xem tab Network,
  tìm API trả về danh sách đề cử và số vote.
- Cho tôi biết: endpoint, dữ liệu mẫu, có cần đăng nhập không, số vote là
  con số thật hay chỉ có % / thứ hạng.
- Tìm giá mỗi vote và các gói vote nếu có công khai.
- Đọc điều khoản sử dụng xem có cấm thu thập tự động không.
- Nếu không lấy được số vote công khai thì dừng lại và báo tôi,
  không tự bịa hay ước lượng số.

BƯỚC 2: THU THẬP
- Python + SQLite. Ưu tiên gọi API trực tiếp, chỉ dùng Playwright nếu bắt buộc.
- Theo dõi cả 2 hạng mục: Nam và Nữ ca sĩ/rapper được yêu thích.
- Mỗi 5 phút lưu một snapshot: thời gian (giờ Việt Nam), hạng mục,
  id, tên nghệ sĩ, số vote, thứ hạng.
- Lỗi mạng thì thử lại; ghi log; khoảng nào mất dữ liệu phải đánh dấu rõ,
  không tính như 0 vote.

BƯỚC 3: THỐNG KÊ
- Vote tăng thêm = chênh lệch giữa các snapshot.
- Mỗi nghệ sĩ và toàn hạng mục: vote theo giờ, theo ngày,
  trung bình 1 giờ, trung bình 1 ngày, giờ cao điểm.
- Khoảng cách giữa các hạng, đặc biệt là mốc Top 10.

BƯỚC 4: QUY RA TIỀN
- Giá vote để trong file config (các gói: số vote, giá VND),
  tôi tự điền nếu không lấy được tự động.
- Quy đổi vote tăng theo giờ/ngày ra VND, ghi rõ là "giá trị ước tính",
  vì có thể có vote miễn phí.
- Máy tính: chọn nghệ sĩ và mục tiêu (vượt người X hoặc vào Top 10)
  → cần thêm bao nhiêu vote, mua gói nào rẻ nhất, tốn bao nhiêu tiền,
  có tính tốc độ tăng của đối thủ đến hạn đóng cổng.

BƯỚC 5: GIAO DIỆN
- Dashboard web chạy local (Streamlit): bảng xếp hạng hiện tại,
  biểu đồ theo giờ và theo ngày, máy tính chi phí, nút xuất Excel/CSV.
- Viết README tiếng Việt: cách cài, cách chạy, cách để tool chạy 24/7.

Tool chỉ đọc dữ liệu, không tự động vote, không tạo tài khoản.