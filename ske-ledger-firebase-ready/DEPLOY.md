# Publish SKE Ledger (the Firebase project is already set up)

Already done for you in the Firebase console: Firestore database (Mumbai), security rules, Email/Password sign-in, web app registered, config filled in.

Last step: put the files online. You need Node.js (nodejs.org, the LTS version). Open a terminal (Command Prompt on Windows) **inside this folder** and run:

    npm install -g firebase-tools
    firebase login
    firebase deploy --only hosting

`firebase login` opens a browser: sign in with the same Google account that owns the project.
When it finishes it prints your address: https://ske-enterprises.web.app

Then open that address, tap **Create account** (the first account becomes Admin), and carry on with SETUP.md from "First sign-in".
