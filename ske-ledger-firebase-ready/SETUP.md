# SKE Ledger on Google (Firebase): going live

Everything runs on Google: **Firebase Authentication** (logins), **Cloud Firestore** (database), **Firebase Hosting** (website). About 30 to 45 minutes.

## 1. Create the Firebase project
1. Go to **console.firebase.google.com** and sign in with your Google account.
2. **Add project**, give it a name (for example `ske-ledger`). You can turn Google Analytics off.

## 2. Turn on logins
**Build > Authentication > Get started > Sign-in method > Email/Password > Enable > Save.**

## 3. Create the database
1. **Build > Firestore Database > Create database.**
2. Pick the location nearest you (for example **asia-south1 (Mumbai)**). **You cannot change this later.**
3. Choose **Production mode**, then **Enable**.

## 4. Install the access rules (important)
1. In Firestore, open the **Rules** tab.
2. Delete everything there, open `firestore.rules` from this folder, copy all of it, paste it in, and click **Publish**.

These rules are what stop a salesman from reading other people's customers. Do not skip this step.

## 5. Connect the app
1. **Project settings (gear icon) > General > Your apps > the web icon `</>`.** Give it any name and register it. (Skip "Firebase Hosting" on that screen.)
2. Firebase shows a `firebaseConfig` block. Copy its values into `firebase-config.js` in this folder (open it in Notepad), replacing each `PASTE_...`. Save.

## 6. Put the app online
**Option A: Firebase Hosting (all Google).** You need Node.js installed (nodejs.org). In a terminal inside this folder:
```
npm install -g firebase-tools
firebase login
firebase use --add        (choose your project, any alias)
firebase deploy
```
It prints an address like `https://ske-ledger.web.app`. This also publishes `firestore.rules` again.

**Option B: any other website host** (for example Netlify Drop: drag this folder onto app.netlify.com/drop). Then add your site's address in **Authentication > Settings > Authorized domains**.

## 7. First sign-in
1. Open your address and tap **Create account**. **The first account created becomes Admin**, so do it yourself first.
2. **Team:** add your salesmen and delivery agents (names, phone numbers).
3. Ask each person to open the address and tap **Create account**. They see "Waiting for access".
4. In **Team > Users** they appear as **Pending**. Tap **Edit**, choose a role and, for salesmen and agents, which one they are. They tap **Check again**.
5. **Imports:** upload your first picklist.

## 8. Test the access rules once (5 minutes)
Make a test account, give it the Salesman role linked to one salesman, and sign in on another browser or phone. It must show only that salesman's customers, and no Expenses, Bank or Team screens. Do the same with a Delivery agent account: only its own picklists.

## Phones
Open the address in Chrome, menu, **Add to Home screen**.

## Things to know
- **Live updates:** changes by one person appear on everyone's screen within a second or two. The app also keeps a copy on each phone, so it keeps working through a short signal loss and uploads when the phone is back online. Keep the app open until the top bar says Saved.
- **Same record at once:** if two people edit the same record at the same moment, the last save wins.
- **Invoice numbers:** each phone reserves a block of 30, so there are no duplicates, but numbers can have gaps.
- **Cost:** the free **Spark** plan has daily limits on database reads, writes and deletes (check the current numbers on firebase.google.com/pricing). Forty daily users may reach them as your data grows. If so, switch the project to **Blaze** (pay as you go, needs a card) and set a **budget alert**. For a business of this size the bill is usually small, but check the pricing page.
- **Backups:** Lists & data > **Download all data (Excel)** whenever you like. Automatic Firestore backups need the Blaze plan (Firestore > Disaster recovery).
- **Salesman or agent with no phone or email:** each person needs an email address to sign in. Any address that can receive mail works.
- **Someone leaves:** Team > Users > remove. They lose access straight away. Also delete them in Authentication > Users if you want the login gone.
- **Delivery agents** can see all customer names and areas, because their picklists show them.
- **Updating the app later:** run `firebase deploy` again (or re-upload the folder). Your data stays in Firestore.
