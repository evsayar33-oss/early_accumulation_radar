"""Telegram bot/chat reachability and optional one-off delivery test, without exposing token."""
from __future__ import annotations
import argparse,json,os,time
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from urllib.error import HTTPError,URLError

def _call(token,method,params,opener=urlopen,sleep=time.sleep):
    # Token appears only in the HTTPS URL. Read-only calls can safely retry;
    # sendMessage cannot: a lost response may follow a successful delivery.
    req=Request("https://api.telegram.org/bot"+token+"/"+method,
                data=urlencode(params).encode("utf8"),method="POST")
    attempts=3 if method in ("getMe","getChat") else 1
    for attempt in range(attempts):
        delay=2**attempt
        try:
            with opener(req,timeout=12) as response:
                data=json.load(response)
                if response.status != 200 or data.get("ok") is not True:
                    raise ValueError("TELEGRAM_API_REJECTED")
                return data.get("result")
        except HTTPError as exc:
            code=exc.code
            retryable=code in (429,500,502,503,504)
            if code==429:
                try:delay=max(delay,int((exc.headers or {}).get("Retry-After",delay)))
                except (ValueError,TypeError):retryable=False
            # Respect a long retry-after by leaving recovery to the next tick.
            if not retryable or delay>20 or attempt+1==attempts:
                raise RuntimeError("TELEGRAM_HTTP_"+str(code)) from None
        except (URLError,TimeoutError,ConnectionError):
            if attempt+1==attempts:
                raise RuntimeError("TELEGRAM_NETWORK_UNREACHABLE") from None
        sleep(delay)

def validate(token,chat_id,send_test=False,call=_call):
    if not token and not chat_id:return "NOT_CONFIGURED"
    if not token or not chat_id:raise ValueError("TELEGRAM_SECRETS_INCOMPLETE")
    bot=call(token,"getMe",{})
    if not isinstance(bot,dict) or not bot.get("is_bot"):raise ValueError("INVALID_TELEGRAM_BOT")
    chat=call(token,"getChat",{"chat_id":chat_id})
    if not isinstance(chat,dict) or str(chat.get("id"))!=str(chat_id):
        raise ValueError("TELEGRAM_CHAT_NOT_ACCESSIBLE")
    if send_test:
        receipt=call(token,"sendMessage",{"chat_id":chat_id,
                        "text":"📡 Early Accumulation Radar: Telegram bağlantı testi başarılı. Bu mesaj işlem sinyali değildir."})
        if not isinstance(receipt,dict) or not receipt.get("message_id"):
            raise ValueError("TELEGRAM_DELIVERY_NOT_ACKNOWLEDGED")
        return "TEST_MESSAGE_ACCEPTED_BY_TELEGRAM"
    return "BOT_AND_CHAT_ACCESSIBLE_NO_MESSAGE_SENT"

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--send-test",action="store_true")
    args=p.parse_args()
    print(validate(os.environ.get("TELEGRAM_BOT_TOKEN",""),
                   os.environ.get("TELEGRAM_CHAT_ID",""),args.send_test))
if __name__=="__main__":main()
