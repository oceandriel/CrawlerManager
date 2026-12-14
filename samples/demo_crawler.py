"""示例爬虫：每 2 秒追加一条 CSV 与一行 JSONL。

上传后启动即可在「产出文件」中下载 CSV / JSONL。
产出目录由平台通过环境变量 CM_OUTPUT_DIR 注入。
"""

import csv
import datetime
import json
import os
import random
import time

OUT_DIR = os.environ.get("CM_OUTPUT_DIR") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "output"
)
os.makedirs(OUT_DIR, exist_ok=True)

CSV_PATH = os.path.join(OUT_DIR, "quotes.csv")
JSONL_PATH = os.path.join(OUT_DIR, "quotes.jsonl")


def main():
    is_new = not os.path.exists(CSV_PATH)
    with open(CSV_PATH, "a", newline="", encoding="utf-8") as csv_file, open(
        JSONL_PATH, "a", encoding="utf-8"
    ) as json_file:
        writer = csv.writer(csv_file)
        if is_new:
            writer.writerow(["time", "price", "volume"])

        round_no = 0
        while True:
            round_no += 1
            now = datetime.datetime.now()
            price = round(random.uniform(90, 110), 2)
            volume = random.randint(100, 9999)
            writer.writerow([now.strftime("%Y-%m-%d %H:%M:%S"), price, volume])
            csv_file.flush()
            json_file.write(
                json.dumps(
                    {
                        "time": now.strftime("%Y-%m-%d %H:%M:%S"),
                        "price": price,
                        "volume": volume,
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
            json_file.flush()
            print(f"[{now.strftime('%H:%M:%S')}] 第 {round_no} 轮采集完成 price={price} volume={volume}", flush=True)
            time.sleep(2)


if __name__ == "__main__":
    main()
