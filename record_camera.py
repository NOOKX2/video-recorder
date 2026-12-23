"""
record_camera.py
=================
โปรแกรมอัดวิดีโอจากกล้องเว็บแคมด้วย Python + OpenCV
เหมาะสำหรับอัดต่อเนื่องเป็นเวลานาน (หลายชั่วโมง)

คุณสมบัติ:
- แบ่งไฟล์วิดีโอเป็นช่วงๆ อัตโนมัติ (default 30 นาที/ไฟล์) เพื่อกันไฟล์เสียหาย/ใหญ่เกินไป
- อ่านค่า FPS จริงจากกล้อง เพื่อให้ความเร็ววิดีโอถูกต้อง
- ใส่ timestamp บนวิดีโอ (เปิด/ปิดได้)
- แจ้งเตือนพื้นที่ดิสก์เหลือน้อย
- กด 'q' ในหน้าต่างพรีวิว หรือ Ctrl+C ใน terminal เพื่อหยุดอัด

วิธีใช้ (ตัวอย่าง):
    python record_camera.py
    python record_camera.py --camera 0 --output C:\Videos --segment-minutes 15
    python record_camera.py --no-preview --no-timestamp
"""

import cv2
import time
import os
import sys
import shutil
import argparse
import datetime


def get_free_space_gb(path: str) -> float:
    """คืนค่าพื้นที่ว่างบนดิสก์ (GB) ของโฟลเดอร์ที่ระบุ"""
    total, used, free = shutil.disk_usage(path)
    return free / (1024 ** 3)


def make_filename(output_dir: str, prefix: str = "cam") -> str:
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    return os.path.join(output_dir, f"{prefix}_{ts}.mp4")


def open_writer(output_dir: str, fps: float, frame_size, fourcc):
    filepath = make_filename(output_dir)
    writer = cv2.VideoWriter(filepath, fourcc, fps, frame_size)
    if not writer.isOpened():
        raise RuntimeError(f"เปิดไฟล์วิดีโอไม่สำเร็จ: {filepath}")
    print(f"[บันทึก] เริ่มไฟล์ใหม่: {filepath}")
    return writer, filepath


def main():
    parser = argparse.ArgumentParser(description="อัดวิดีโอจากกล้องเว็บแคมเป็นเวลานาน")
    parser.add_argument("--camera", type=int, default=0,
                         help="index ของกล้อง (default: 0)")
    parser.add_argument("--output", type=str, default="recordings",
                         help="โฟลเดอร์เก็บไฟล์วิดีโอ (default: ./recordings)")
    parser.add_argument("--segment-minutes", type=float, default=30,
                         help="ความยาวแต่ละไฟล์เป็นนาที ก่อนตัดไฟล์ใหม่ (default: 30)")
    parser.add_argument("--width", type=int, default=None,
                         help="ความกว้างภาพที่ต้องการ (ถ้าไม่ระบุใช้ค่า default ของกล้อง)")
    parser.add_argument("--height", type=int, default=None,
                         help="ความสูงภาพที่ต้องการ (ถ้าไม่ระบุใช้ค่า default ของกล้อง)")
    parser.add_argument("--fps", type=float, default=None,
                         help="กำหนด FPS เอง (ถ้าไม่ระบุจะอ่านจากกล้อง หรือ fallback เป็น 20)")
    parser.add_argument("--no-preview", action="store_true",
                         help="ไม่ต้องแสดงหน้าต่างพรีวิว (อัดแบบ background) — หยุดด้วย Ctrl+C")
    parser.add_argument("--no-timestamp", action="store_true",
                         help="ไม่ต้องใส่ตัวอักษรวันที่-เวลาบนวิดีโอ")
    parser.add_argument("--min-free-gb", type=float, default=1.0,
                         help="ถ้าดิสก์เหลือน้อยกว่าค่านี้ (GB) จะหยุดอัดอัตโนมัติ (default: 1.0)")

    args = parser.parse_args()

    os.makedirs(args.output, exist_ok=True)

    cap = cv2.VideoCapture(args.camera, cv2.CAP_DSHOW)  # CAP_DSHOW ช่วยให้เปิดกล้องบน Windows ไวและนิ่งกว่า
    if not cap.isOpened():
        print(f"เปิดกล้อง index {args.camera} ไม่สำเร็จ ลองเปลี่ยนเลข --camera ดูครับ (เช่น 0, 1, 2)")
        sys.exit(1)

    if args.width:
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    if args.height:
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)

    frame_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    frame_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    cam_fps = cap.get(cv2.CAP_PROP_FPS)
    if args.fps:
        fps = args.fps
    elif cam_fps and cam_fps > 1:
        fps = cam_fps
    else:
        fps = 20.0  # fallback เผื่อกล้องไม่รายงานค่า FPS ที่ถูกต้อง

    print(f"ความละเอียด: {frame_w}x{frame_h}  |  FPS: {fps:.2f}")
    print(f"โฟลเดอร์บันทึก: {os.path.abspath(args.output)}")
    print(f"ตัดไฟล์ใหม่ทุก: {args.segment_minutes} นาที")
    print("กด 'q' ที่หน้าต่างพรีวิว หรือ Ctrl+C ใน terminal เพื่อหยุด\n")

    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer, current_file = open_writer(args.output, fps, (frame_w, frame_h), fourcc)

    segment_seconds = args.segment_minutes * 60
    segment_start_time = time.time()
    last_space_check = time.time()

    try:
        while True:
            ret, frame = cap.read()
            if not ret:
                print("อ่านภาพจากกล้องไม่ได้ ลองใหม่...")
                time.sleep(0.5)
                continue

            if not args.no_timestamp:
                now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cv2.putText(frame, now_str, (10, frame_h - 15),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2, cv2.LINE_AA)

            writer.write(frame)

            if not args.no_preview:
                cv2.imshow("Recording (กด q เพื่อหยุด)", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    print("ได้รับคำสั่งหยุดจากผู้ใช้ (กด q)")
                    break

            # ตรวจสอบว่าถึงเวลาตัดไฟล์ใหม่หรือยัง
            if time.time() - segment_start_time >= segment_seconds:
                writer.release()
                print(f"[บันทึก] ปิดไฟล์: {current_file}")
                writer, current_file = open_writer(args.output, fps, (frame_w, frame_h), fourcc)
                segment_start_time = time.time()

            # ตรวจสอบพื้นที่ดิสก์ทุกๆ 30 วินาที
            if time.time() - last_space_check >= 30:
                free_gb = get_free_space_gb(args.output)
                if free_gb < args.min_free_gb:
                    print(f"⚠️ ดิสก์เหลือน้อย ({free_gb:.2f} GB) หยุดอัดอัตโนมัติเพื่อป้องกันไฟล์เสียหาย")
                    break
                last_space_check = time.time()

    except KeyboardInterrupt:
        print("\nได้รับคำสั่งหยุดจาก Ctrl+C")

    finally:
        writer.release()
        cap.release()
        if not args.no_preview:
            cv2.destroyAllWindows()
        print(f"[บันทึก] ปิดไฟล์สุดท้าย: {current_file}")
        print("อัดวิดีโอเสร็จสิ้น")


if __name__ == "__main__":
    main()
