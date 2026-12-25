Redow web (browser version of redow.py)

Ye ek hi HTML file hai: redow-web.html. Ise Chrome ya Edge mein kholo, kuch install nahi karna.
Phone ko USB data cable se lagao, "Phone connect karo" dabao. Files sirf phone se padhi jati hain.
Kahin upload nahi hota. Wapas daalna sirf "Phone mein wapas daalo" par hota hai.

Limits
- Bina root ke, phone ki andar ki deleted files aam taur par wapas nahi aati.
- Pehle Google Photos ka Bin, Files by Google ka trash, Gallery ka Recycle bin dekho.
- Reload par nayi key banti hai, phone "Allow" phir puch sakta hai.
- WebUSB sirf HTTPS ya localhost par chalta hai, aur sirf Chrome/Edge desktop par.
- Ye USB part bina asli phone ke test nahi hua. Logic ke unit tests (npm test) pass hain.

Build (sirf developer ke liye)
  npm install
  npm test
  npm run build      -> redow-web.html banta hai
