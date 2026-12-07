"""第 7 课：Google 登录授权（OAuth）

程序要"代表公司的 Google 帐号"写日历、寄信，就要先拿到授权：
1. 第一次：浏览器打开 Google 登录页 → 选帐号 → 按"允许"
2. Google 给一张"通行证"，存在 secrets/token.json
3. 之后程序自动用这张通行证；过期了会用 refresh token 自动换新的，不用再登录

两个机密文件（都在 secrets/，绝对不能上传）：
    credentials.json   Google 发给"这个 App"的身份证明（在 Google Cloud 建立后下载）
    token.json         你按过"允许"之后拿到的通行证

为什么叫 OAuth？
    程序不用知道你的 Google 密码。你在 Google 的网页上登录、按允许，
    Google 只发给程序一张"有限权限"的通行证（只能用日历和 Gmail），随时可以撤销。

一次就把 Calendar 和 Gmail 要的权限都拿齐，之后不用重新授权。

用法（在 AI Customer Service 1 资料夹里）：
    "../AI Customer Service/.venv/Scripts/python.exe" -m integrations.google_auth     第一次登录授权
"""

from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

SECRETS_DIR = Path(__file__).resolve().parent.parent / "secrets"
CLIENT_FILE = SECRETS_DIR / "credentials.json"   # 从 Google Cloud 下载的 OAuth 客户端
TOKEN_FILE = SECRETS_DIR / "token.json"          # 登录后自动产生

# 权限范围（scope）：只要这两样，Google 登录页会列出来让你确认
SCOPES = [
    "https://www.googleapis.com/auth/calendar",       # 建日历、新增／修改／删除活动
    "https://www.googleapis.com/auth/gmail.modify",   # 读信、发信（之后寄确认信用）
]

RELOGIN_HINT = "请删除 secrets/token.json，再运行 python -m integrations.google_auth 重新登录。"


class GoogleAuthError(RuntimeError):
    """Google 授权有问题（没登录过、过期、被撤销）。服务器上不能自动登录，只能报错请人处理。"""


def get_credentials(interactive=False):
    """取得 Google 授权（通行证）。

    interactive=False（程序自己跑的时候）：授权有问题就直接报错，不会卡住等人登录。
    interactive=True（你在终端手动运行时）：授权有问题就打开浏览器重新登录。
    """
    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    if creds and creds.valid:
        return creds                       # 通行证还有效，直接用

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())       # 过期了：用 refresh token 自动换一张新的
        except RefreshError as error:
            if not interactive:
                raise GoogleAuthError(f"Google 授权已过期或被撤销（{error}）。{RELOGIN_HINT}") from error
            creds = None

    if not creds or not creds.valid:
        if not interactive:
            raise GoogleAuthError(f"还没有有效的 Google 授权。{RELOGIN_HINT}")
        if not CLIENT_FILE.exists():
            raise FileNotFoundError(f"找不到 {CLIENT_FILE}，请先把 credentials.json 放进 secrets/")
        flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
        creds = flow.run_local_server(port=0)   # 打开浏览器让你登录

    # 新的（或换新的）通行证存起来，下次直接用
    SECRETS_DIR.mkdir(exist_ok=True)
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


if __name__ == "__main__":
    get_credentials(interactive=True)
    print(f"✅ 登录成功，授权已存到 {TOKEN_FILE}")
