import network
import time
import json
import dht
import machine
import ubinascii
from machine import Pin, PWM
from umqtt.simple import MQTTClient

# ==================== 基本設定 ====================

STUDENT_ID = "學號"

WIFI_SSID = "網路名稱"
WIFI_PASS = "網路密碼"

MQTT_BROKER = "MQTT 伺服器位址"
MQTT_PORT = "MQTT 連接埠"
MQTT_USER = "MQTT 帳號"
MQTT_PASS = "MQTT 密碼"

TOPIC = (STUDENT_ID + "/aita/esp32/dht22").encode()
REQUEST_TOPIC = TOPIC + b"/request"

# 實際使用 DHT11 就填 11，DHT22 就填 22
DHT_MODEL = 11

DHT_PIN = 4
BUZZER_PIN = 25
LED_R_PIN = 23
LED_G_PIN = 22

HUMI_RED = 60
HUMI_BEEP = 75

BEEP_FREQ = 200
BEEP_DUTY = 300
BEEP_TIME = 0.5

INTERVAL = 2
MAX_HISTORY = 20

history = []
status_requested = False

CLIENT_ID_LIST = [
    STUDENT_ID.encode(),
    (STUDENT_ID + "-esp32").encode(),
    b"esp32-" + ubinascii.hexlify(machine.unique_id())
]

# ==================== 硬體初始化 ====================

led_r = Pin(LED_R_PIN, Pin.OUT, value=0)
led_g = Pin(LED_G_PIN, Pin.OUT, value=0)

buzzer = PWM(Pin(BUZZER_PIN), freq=BEEP_FREQ)
buzzer.duty(0)

# ==================== 感測器 ====================

def make_sensor(model):
    """依照型號建立 DHT 感測器。"""
    if model == 11:
        return dht.DHT11(Pin(DHT_PIN))
    elif model == 22:
        return dht.DHT22(Pin(DHT_PIN))
    else:
        raise ValueError("DHT_MODEL must be 11 or 22")


def read_sensor(sensor):
    """讀取溫濕度並回傳字典。"""
    sensor.measure()

    return {
        "temperature": sensor.temperature(),
        "humidity": sensor.humidity()
    }


def add_history(reading):
    """儲存最近指定筆數的感測資料。"""
    history.append(reading)

    if len(history) > MAX_HISTORY:
        history.pop(0)


# ==================== Wi-Fi ====================

def wifi_connect():
    """連接 Wi-Fi，最多等待 30 秒。"""
    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)

    if not wlan.isconnected():
        print("Connecting Wi-Fi...")

        wlan.disconnect()
        time.sleep(1)
        wlan.connect(WIFI_SSID, WIFI_PASS)

        for i in range(30):
            if wlan.isconnected():
                break
            time.sleep(1)

    if not wlan.isconnected():
        raise OSError("Wi-Fi connect failed")

    print("Wi-Fi connected")
    print("IP:", wlan.ifconfig()[0])

    return wlan


# ==================== MQTT ====================

def on_message(topic, message):
    """處理 MQTT 訂閱訊息。"""
    global status_requested

    print("MQTT received:", topic, message)

    if topic == REQUEST_TOPIC and message == b"status":
        status_requested = True


def close_mqtt(client):
    """關閉 MQTT 連線。"""
    if client is not None:
        try:
            client.disconnect()
        except Exception:
            pass


def mqtt_connect(index=0):
    """
    依序嘗試 MQTT Client ID。
    使用遞迴重試，所有候選都失敗時停止。
    """
    if index >= len(CLIENT_ID_LIST):
        raise OSError("All MQTT connection attempts failed")

    cid = CLIENT_ID_LIST[index]
    client = None

    try:
        client = MQTTClient(
            cid,
            MQTT_BROKER,
            port=MQTT_PORT,
            user=MQTT_USER.encode(),
            password=MQTT_PASS.encode(),
            keepalive=60,
            ssl=True
        )

        client.connect()

        client.set_callback(on_message)
        client.subscribe(REQUEST_TOPIC, qos=1)

        print("MQTT connected, client id:", cid)
        print("Publish topic:", TOPIC)
        print("Subscribed:", REQUEST_TOPIC)

        return client

    except Exception as e:
        print("MQTT connect failed:", cid, e)

        close_mqtt(client)
        time.sleep(1)

        return mqtt_connect(index + 1)


def publish_reading(client, reading):
    """使用原本的 MQTT 發布方式傳送溫濕度。"""
    payload = json.dumps(reading)

    client.publish(TOPIC, payload)

    print("MQTT published:", payload)


# ==================== LED 與蜂鳴器 ====================

def show_led(is_red):
    """依濕度控制紅綠 LED。"""
    if is_red:
        led_g.value(0)
        led_r.value(1)
    else:
        led_r.value(0)
        led_g.value(1)


def beep_once():
    """讓蜂鳴器短響一次。"""
    try:
        buzzer.freq(BEEP_FREQ)
        buzzer.duty(BEEP_DUTY)
        time.sleep(BEEP_TIME)

    finally:
        buzzer.duty(0)


def control_outputs(humidity):
    """依照濕度控制 LED 和蜂鳴器。"""
    if humidity >= HUMI_RED:
        show_led(True)

        if humidity > HUMI_BEEP:
            print("Red LED + buzzer")
            beep_once()
        else:
            print("Red LED")

    else:
        show_led(False)
        print("Green LED")


# ==================== 主程式 ====================

def main():
    """執行感測、燈號控制與 MQTT 發布訂閱。"""
    global status_requested

    sensor = make_sensor(DHT_MODEL)

    wlan = None
    client = None
    latest = None

    try:
        while True:

            # 1. 讀取溫濕度
            try:
                latest = read_sensor(sensor)

                temperature = latest["temperature"]
                humidity = latest["humidity"]

                print(
                    "Temperature: {:.1f} C, Humidity: {:.1f}%".format(
                        temperature, humidity
                    )
                )

                # 2. 儲存歷史資料
                add_history(latest)

                # 3. 控制 LED 與蜂鳴器
                control_outputs(humidity)

            except OSError as e:
                latest = None
                print("DHT read failed:", e)

            # 4. Wi-Fi 與 MQTT 連線
            try:
                if wlan is None or not wlan.isconnected():
                    close_mqtt(client)
                    client = None

                    wlan = wifi_connect()

                if client is None:
                    client = mqtt_connect()

                # 5. 接收訂閱訊息
                client.check_msg()

                # 6. 處理狀態查詢
                if status_requested:
                    print("Status requested")
                    status_requested = False

                # 7. 自動發布最新讀值
                if latest is not None:
                    publish_reading(client, latest)

            except Exception as e:
                print("Network/MQTT error:", e)

                close_mqtt(client)
                client = None

                print("Will reconnect in next loop")

            # 8. 等待下次量測
            time.sleep(max(2, INTERVAL))

    except KeyboardInterrupt:
        print("Program stopped")

    finally:
        close_mqtt(client)

        buzzer.duty(0)
        buzzer.deinit()

        led_r.value(0)
        led_g.value(0)

        print("DHT demo done!")


# ==================== 程式入口 ====================

if __name__ == "__main__":
    main()
