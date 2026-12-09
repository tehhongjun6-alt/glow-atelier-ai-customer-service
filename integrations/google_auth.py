"""Google 登录授权（OAuth）
Google sign-in authorisation (OAuth)

程序要"代表公司的 Google 帐号"写日历、寄信，就要先拿到授权：
To write calendar events and send email on behalf of the company's Google account, the program first needs authorisation:
1. 第一次：浏览器打开 Google 登录页 → 选帐号 → 按"允许"
1. First time: the browser opens Google's sign-in page → pick the account → click "Allow"
2. Google 给一张"通行证"，存在 secrets/token.json
2. Google issues a pass, saved in secrets/token.json
3. 之后程序自动用这张通行证；过期了会用 refresh token 自动换新的，不用再登录
3. After that the program uses the pass automatically; when it expires the refresh token renews it, no new sign-in needed

两个机密文件（都在 secrets/，绝对不能上传）：
Two secret files (both in secrets/, never uploaded):
    credentials.json   Google 发给"这个 App"的身份证明（在 Google Cloud 建立后下载）
    credentials.json   Google's proof of identity for this app (downloaded after creating it in Google Cloud)
    token.json         你按过"允许"之后拿到的通行证
    token.json         the pass received after clicking "Allow"

为什么叫 OAuth？
Why OAuth?
    程序不用知道你的 Google 密码。你在 Google 的网页上登录、按允许，
    The program never learns the Google password. You sign in on Google's own page and click Allow,
    Google 只发给程序一张"有限权限"的通行证（只能用日历和 Gmail），随时可以撤销。
    and Google gives the program a limited pass (calendar and Gmail only) that can be revoked at any time.

一次就把 Calendar 和 Gmail 要的权限都拿齐，之后不用重新授权。
Calendar and Gmail permissions are requested together, so no new authorisation is needed later.

用法（在项目文件夹里）：
Usage (in the project folder):
    .venv/Scripts/python.exe -m integrations.google_auth     第一次登录授权
    .venv/Scripts/python.exe -m integrations.google_auth     first-time sign-in
"""

from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

SECRETS_DIR = Path(__file__).resolve().parent.parent / "secrets"
# 从 Google Cloud 下载的 OAuth 客户端
# The OAuth client downloaded from Google Cloud
CLIENT_FILE = SECRETS_DIR / "credentials.json"
# 登录后自动产生
# Created automatically after sign-in
TOKEN_FILE = SECRETS_DIR / "token.json"

# 权限范围（scope）：只要这两样，Google 登录页会列出来让你确认
# Permission scopes: only these two, listed on Google's sign-in page for confirmation
SCOPES = [
    # 建日历、新增／修改／删除活动
    # Calendar: create, update and delete events
    "https://www.googleapis.com/auth/calendar",
    # 读信、发信（寄确认信、自动回信用）
    # Read and send mail (for confirmations and auto-replies)
    "https://www.googleapis.com/auth/gmail.modify",
]

RELOGIN_HINT = "请删除 secrets/token.json，再运行 python -m integrations.google_auth 重新登录。"


class GoogleAuthError(RuntimeError):
    """Google 授权有问题（没登录过、过期、被撤销）。服务器上不能自动登录，只能报错请人处理。
    A Google authorisation problem (never signed in, expired, revoked). A server cannot sign in by itself, so it raises an error for a person to fix.
    """


def get_credentials(interactive=False):
    """取得 Google 授权（通行证）。
    Get the Google authorisation (the pass).

    interactive=False（程序自己跑的时候）：授权有问题就直接报错，不会卡住等人登录。
    interactive=False (when the program runs by itself): raise an error on any problem instead of waiting for a sign-in.
    interactive=True（你在终端手动运行时）：授权有问题就打开浏览器重新登录。
    interactive=True (when run by hand in a terminal): open the browser to sign in again on any problem.
    """
    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    # 通行证还有效，直接用
    # The pass is still valid, use it
    if creds and creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        try:
            # 过期了：用 refresh token 自动换一张新的
            # Expired: renew it automatically with the refresh token
            creds.refresh(Request())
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
        # 打开浏览器让你登录
        # Open the browser to sign in
        creds = flow.run_local_server(port=0)

    # 新的（或换新的）通行证存起来，下次直接用
    # Save the new (or renewed) pass for next time
    SECRETS_DIR.mkdir(exist_ok=True)
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


if __name__ == "__main__":
    get_credentials(interactive=True)
    print(f"✅ 登录成功，授权已存到 {TOKEN_FILE}")
