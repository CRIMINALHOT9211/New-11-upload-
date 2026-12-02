from flask import Flask
app = Flask(__name__)

@app.route('/')
def hello_world():
    return """
<!DOCTYPE html>
<html lang="en">

<body>
    <div class="container" style="bg-dark text-red text-center py-3 mt-5">
        <a href="https://github.com/nikhilsainiop" class="card">
            <p>
	    <center>
	        <br
              /><br
              />▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄▄<br 
	      />██░▄▄▄░█░▄▄▀█▄░▄██░▀██░█▄░▄██<br 
              />██▄▄▄▀▀█░▀▀░██░███░█░█░██░███<br 
	      />██░▀▀▀░█░██░█▀░▀██░██▄░█▀░▀██<br 
              />▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀<br 
	      /><br
              /><br>
                <b>POWERED BY PRIME GHOST UPLOADER</b>
		</center>
            </p>
        </a>
    </div>
	<br></br>
        <center>
	<footer class="bg-dark text-white text-center py-3 mt-5">
		<div class="footer__copyright">
            <p class="footer__copyright-info">
                © 2026 PRIME GHOST | PRIME GHOST UPLOADER. All rights reserved.
            </p>
        </div>
    </footer>
    </center>
</body>

</html>
"""


if __name__ == "__main__":
    # Hosting panels often execute app.py by default. Do not start the Flask
    # development server here: start the Telegram bot process instead.
    import os
    import sys
    ROOT = os.path.dirname(os.path.abspath(__file__))
    os.chdir(ROOT)
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    os.execv(sys.executable, [sys.executable, os.path.join(ROOT, "main.py")])
