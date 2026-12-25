# Redow

Phone se deleted files wapas lene ka tool. Do versions hain: desktop (`redow.py`) aur browser (Redow Web).

## Redow Web (browser version)

Live page: https://gopalpatelmalvi.github.io/Redow/

Ye page computer ke browser mein chalta hai. Kuch install nahi karna. Files sirf phone se padhi jati hain, kahin upload nahi hoti.

### Kaise chalayein

1. Chrome ya Edge kholo. Ye sirf computer par chalta hai, phone ke browser par nahi.
2. Phone mein USB debugging chalu karo. Pehle Settings > About phone mein "Build number" 7 baar tap karo, phir Developer options mein "USB debugging" on karo.
3. Phone ko USB data cable se computer se lagao. Phone par "Allow USB debugging" aaye to Allow dabao.
4. Upar wale link ko browser mein kholo, phir "Phone connect karo" dabao.
5. Agar phone connect na ho, aur computer par adb chalta ho, to Command Prompt ya Terminal mein `adb kill-server` likho, phir phone dobara lagao.

### Sach baat (limits)

- Bina root ke, phone ke andar ki deleted files aam taur par wapas nahi aati. Pehle Google Photos ka Bin, Files by Google ka trash aur Gallery ka Recycle bin dekho.
- Page reload karne par nayi key banti hai, aur phone "Allow" phir puch sakta hai.
- WebUSB sirf HTTPS ya localhost par chalta hai, aur sirf Chrome/Edge desktop par.
- USB wala part asli phone par abhi test nahi hua. Logic ke unit tests pass hain.

## Repo ke folder

- `docs/index.html`: Redow Web ka page (GitHub Pages isi se chalta hai).
- `web/`: Redow Web ke sources, build aur tests. Developer ke liye: `cd web`, phir `npm install`, `npm test`, `npm run build` (`redow-web.html` banta hai; ise `docs/index.html` ke naam se copy karo).
- `redow.py`: desktop version.
