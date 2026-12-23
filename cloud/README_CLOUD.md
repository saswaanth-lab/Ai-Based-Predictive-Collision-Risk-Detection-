# Cloud dashboard

How it works: the AI runs on your computer (app.py). It sends events, a status
line and a small picture to this online server. Anyone with the password can
open the website.

## 1. Make two secrets
    python -c "import secrets; print(secrets.token_urlsafe(24))"
Run it twice: one is API_KEY (the computer uses it), one is DASH_PASSWORD
(you type it to log in; you can choose your own instead).

## 2. Put the server online (PythonAnywhere free)
1. Sign up for a free Beginner account at pythonanywhere.com.
2. Files tab -> upload cloud_server.zip. Open a Bash console and run:
       unzip cloud_server.zip
3. Web tab -> Add a new web app -> Manual configuration -> newest Python.
4. Set "Source code" to /home/YOURNAME/cloud
5. Click the WSGI configuration file link, delete everything, paste:

       import os, sys
       sys.path.insert(0, "/home/YOURNAME/cloud")
       os.environ["API_KEY"] = "your-api-key"
       os.environ["DASH_PASSWORD"] = "your-dashboard-password"
       from cloud_app import app as application

6. Save, then click the green Reload button on the Web tab.
7. Open https://YOURNAME.pythonanywhere.com and log in.

Free accounts must press the extend/"Run until" button on the Web tab about
once a month, or the site stops. Check the host's current free-plan rules.

## 3. Connect your computer
1. In the project folder copy cloud.example.json to cloud.json.
2. Put your website address, your API_KEY and a site name in it.
3. Run python app.py, start the camera. The local page header shows
   "Cloud: connected". The online dashboard shows the site as Online.
If the internet drops, events wait in memory and are sent later.

## Test on your own computer first
    set API_KEY=test123          (PowerShell: $env:API_KEY="test123")
    set DASH_PASSWORD=pw123
    set INSECURE_COOKIES=1
    python cloud_app.py          -> http://127.0.0.1:5000
(Use another port or computer for app.py: python app.py --port 5001 with
 cloud.json url http://127.0.0.1:5000)

## Other hosts
Any host that runs Flask works (gunicorn cloud_app:app). Choose one with a
persistent disk, because history is saved in a file. Render's free plan
erases local files on restart and sleeps when idle, so history would be lost.

## Security notes
- Always use an https:// address when it is on the internet.
- Never share cloud.json or the WSGI file; they contain your key.
- Only logged-in people can see pictures. Pictures of people on public roads
  can be personal data: check your college/local rules before real use.
- Old events are deleted automatically (newest 3000 are kept).
