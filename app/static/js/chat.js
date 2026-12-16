import {api, arrayBuffertoBase64, Base64toArrayBuffer, ConnectionError, connectionNotice, element, formatDay, formatTime, wait}
    from "./functions.js";
import {encryptionManager} from "./encryption.js";
import {WrongPasswordError, xorManager} from "./xor.js";

const FILE_TYPES = ["text/plain", "application/pdf", "image/png", "image/jpeg"];
const GROUP_SECONDS = 5 * 60;

const label = (senderID, recipientID, dataFormat) => `${senderID}>${recipientID}:${dataFormat}`;


export class ChangedMessageError extends Error {}

//One signed-in person: their keys, their socket, and encrypting and decrypting for them.
export class ChatClient extends EventTarget {

    constructor({userID, keyStore, token = null}) {
        super();
        this.userID = userID;
        this.keyStore = keyStore;
        this.token = token;
        this.sessions = new Map();  //contact ID to the session this browser sends with
        this.AESKeys = new Map();   //session ID to its unwrapped AES key
    }

    api(path, options = {}) {
        return api(path, {...options, token: this.token});
    }

    async start() {
        if (!window.crypto?.subtle) {
            throw new Error("Encryption only works over HTTPS or on localhost. Open this site with https://.");
        }
        this.keys = await this.keyStore.getKeys();
        const published = await this.api(`/get-RSA-public-key/${this.userID}`);

        if (!this.keys) {
            this.keys = await encryptionManager.generateRSAKeyPair();
            await this.keyStore.saveKeys(this.keys);
            await this.publishKey();
            this.newBrowser = published !== null;
        } else if (published === null) {
            await this.publishKey();
        } else {
            //Someone has since signed in to this account in a different browser
            this.replaced = published.n !== this.keys.publicKey.n;
        }

        this.socket = io({auth: {demoToken: this.token}});
        this.socket.on("message", message => this.announce("message", message));
        this.socket.on("cipher", choice => this.announce("cipher", choice));
        this.socket.on("connect", () => this.announce("connection", true));
        this.socket.on("disconnect", reason => {
            this.announce("connection", false);
            //The server closes every connection when a password changes. Those still logged in come back,
            //after a moment for another tab to receive the new login cookie
            if (reason === "io server disconnect") setTimeout(() => this.socket.connect(), 1000);
        });
        this.socket.on("connect_error", error => {
            this.announce("connection", false);
            if (this.socket.active) return;  //It is already trying again
            if (error.message === "retry") setTimeout(() => this.socket.connect(), 3000);
            else this.announce("refused");
        });
    }

    announce(type, detail) {
        this.dispatchEvent(new CustomEvent(type, {detail}));
    }

    async publishKey() {
        await this.api("/update-RSA-public-key", {
            method: "POST", repeat: true, body: {publicKey: this.keys.publicKey}});
        this.replaced = false;
        this.sessions.clear();
    }

    //Returns what the contact says they send with. It is only for showing
    async openChat(contactID) {
        let reply = await this.socket.emitWithAck("open-chat", contactID);
        while (reply.retry) {
            await wait(3000);
            reply = await this.socket.emitWithAck("open-chat", contactID);
        }
        const {cipher} = await this.keyStore.getChoice(contactID);
        //This browser decides, so if the server has something else it is put right
        if (reply.ok && reply.cipher !== cipher) this.socket.emit("choose-cipher", contactID, cipher);
        return reply.contactCipher;
    }

    //Only ever called when the user of this browser picks a cipher
    async chooseCipher(contactID, cipher) {
        const choice = {...await this.keyStore.getChoice(contactID), cipher};
        await this.keyStore.saveChoice(contactID, choice);
        this.socket.emit("choose-cipher", contactID, cipher);
        return choice;
    }

    async addPassword(contactID, password) {
        const choice = await this.keyStore.getChoice(contactID);
        const updated = {...choice, passwords: [await xorManager.importPassword(password), ...choice.passwords]};
        await this.keyStore.saveChoice(contactID, updated);
        return updated;
    }

    getContactKey(contactID) {
        return this.api(`/get-RSA-public-key/${contactID}`);
    }

    //Reuses one AES key per contact until either person's RSA key changes
    async getSession(contactID) {
        const contactKey = await this.getContactKey(contactID);
        if (!contactKey) throw new Error("They have not opened Live Messenger yet, so there is no key to encrypt for.");

        const existing = this.sessions.get(contactID);
        if (existing && existing.contactKey.n === contactKey.n) return existing;

        const AESKey = await encryptionManager.generateAESKey();
        const [mine, theirs] = await Promise.all(
            [this.keys.publicKey, contactKey].map(key => encryptionManager.wrapAESKey(AESKey, key)));
        const {sessionID} = await this.api(`/insert-session/${contactID}`, {method: "POST", body: {
            senderEncryptedAESKey: arrayBuffertoBase64(mine),
            recipientEncryptedAESKey: arrayBuffertoBase64(theirs),
        }});

        const session = {sessionID, AESKey, contactKey};
        this.sessions.set(contactID, session);
        this.AESKeys.set(sessionID, AESKey);
        return session;
    }

    //The outgoing message keeps its clientID, so trying again can never store it twice
    async send(contactID, outgoing) {
        if (!this.socket.connected) throw new ConnectionError("No connection.");
        if (!outgoing.packet) {
            const {sessionID, AESKey} = await this.getSession(contactID);
            const {cipher} = outgoing;
            const data = outgoing.file
                ? encryptionManager.packFile(outgoing.file.name, outgoing.file.type, outgoing.file.data)
                : new TextEncoder().encode(outgoing.text);
            const dataFormat = outgoing.file ? "file" : "text";
            const details = label(this.userID, contactID, dataFormat);
            const {IV, salt, content} = cipher === "XOR"
                ? await xorManager.encryptData(data, (await this.keyStore.getChoice(contactID)).passwords[0], details)
                : await encryptionManager.encryptData(data, AESKey, details);
            outgoing.packet = {
                sessionID, dataFormat, cipher, clientID: outgoing.clientID, IV: arrayBuffertoBase64(IV),
                salt: salt ? arrayBuffertoBase64(salt) : null,
                content: outgoing.file ? content : arrayBuffertoBase64(content),
            };
        }
        //Long enough for a large file on a slow connection
        const patience = 10000 + (outgoing.file ? outgoing.file.data.byteLength / 25 : 0);
        const reply = await this.socket.timeout(patience).emitWithAck("message", outgoing.packet)
            .catch(() => { throw new ConnectionError("No connection."); });
        if (reply.retry) throw new ConnectionError(reply.error);
        if (reply.error) throw new Error(reply.error);
        return reply;
    }

    //Waits until it is worth sending again
    async reconnected() {
        if (this.socket.connected) return wait(5000);
        return new Promise(resolve => { this.socket.once("connect", resolve); });
    }

    async getContent(message) {
        if (message.dataFormat !== "file") return Base64toArrayBuffer(message.content);
        const headers = this.token ? {"X-Demo-Token": this.token} : {};
        const response = await fetch(`/get-file/${message.messageID}`, {headers});
        if (!response.ok) throw new TypeError("The file could not be downloaded");
        return response.arrayBuffer();
    }

    async decryptAES(message, content, IV, details) {
        if (!this.AESKeys.has(message.sessionID)) {
            this.AESKeys.set(message.sessionID, await encryptionManager.unwrapAESKey(
                Base64toArrayBuffer(message.encryptedAESKey), this.keys.privateKey));
        }
        //The key fits this browser, so if the message does not open, the message is what changed
        return encryptionManager.decryptData(content, this.AESKeys.get(message.sessionID), IV, details)
            .catch(() => { throw new ChangedMessageError("This message was changed after it was sent."); });
    }

    //Tries each password used in this chat, newest first
    async decryptXOR(message, content, IV, details, passwords) {
        for (const password of passwords) {
            try {
                return await xorManager.decryptData(content, password, IV, Base64toArrayBuffer(message.salt), details);
            } catch (error) {
                if (!(error instanceof WrongPasswordError)) throw error;
            }
        }
        throw new WrongPasswordError("None of the passwords for this chat open this message.");
    }

    //Whether a typed password opens a message
    async opens(message, password) {
        const key = await xorManager.importPassword(password);
        return this.decrypt(message, [key]).then(() => true, error => {
            if (error instanceof WrongPasswordError) return false;
            throw error;
        });
    }

    async decrypt(message, passwords = null) {
        const content = await this.getContent(message);
        const IV = Base64toArrayBuffer(message.IV);
        const details = label(message.senderID, message.recipientID, message.dataFormat);
        let data;
        if (message.cipher === "XOR") {
            const contactID = message.senderID === this.userID ? message.recipientID : message.senderID;
            passwords ??= (await this.keyStore.getChoice(contactID)).passwords;
            data = await this.decryptXOR(message, content, IV, details, passwords);
        } else {
            data = await this.decryptAES(message, content, IV, details);
        }
        return message.dataFormat === "file"
            ? {file: encryptionManager.unpackFile(data)}
            : {text: new TextDecoder().decode(data)};
    }
}


function unreadableReason(error) {
    if (error instanceof WrongPasswordError) return "password";
    if (error instanceof ChangedMessageError) return "changed";
    return error instanceof TypeError ? "download" : "browser";  //fetch reports a lost connection as a TypeError
}

function unreadableText(reason, count) {
    const many = count > 1;
    const messages = many ? `${count} messages` : "This message";
    return {
        password: `${messages} ${many ? "need" : "needs"} the right XOR password.`,
        changed: `${messages} ${many ? "were" : "was"} changed after being sent, so ${many ? "they were" : "it was"} refused.`,
        download: `${many ? `${count} files` : "This file"} could not be downloaded. Reload the page to try again.`,
        browser: `${messages} can't be opened in this browser.`,
    }[reason];
}

//One conversation on the page: the messages and the box to write in.
export class ChatView {

    constructor(root, client, {maxFileBytes, readyPassword = ""}) {
        this.client = client;
        this.maxFileBytes = maxFileBytes;
        this.readyPassword = readyPassword;
        this.find = role => root.querySelector(`[data-role=${role}]`);
        this.thread = this.find("thread");
        this.input = this.find("input");
        this.unsent = new Map();
        this.shown = new Set();
        this.queue = Promise.resolve();

        this.find("composer").addEventListener("submit", event => {
            event.preventDefault();
            const text = this.input.value.trim();
            if (!text || !this.contact || !this.choice) return;
            this.input.value = "";
            this.resizeInput();
            this.deliver({clientID: crypto.randomUUID(), text});
        });
        this.input.addEventListener("input", () => this.resizeInput());
        window.addEventListener("resize", () => this.resizeInput());
        this.resizeInput();
        this.input.addEventListener("keydown", event => {
            if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
                event.preventDefault();
                this.find("composer").requestSubmit();
            }
        });
        this.find("file").addEventListener("change", event => this.sendFile(event.target));

        this.find("use-aes").onclick = () => this.useAES();
        this.find("use-xor").onclick = () => this.askPassword();
        this.find("cancel-password").onclick = () => this.find("password-dialog").close();
        this.find("change-password").onclick = () => this.showPasswordField(true);
        this.find("password").addEventListener("input", () => this.showPasswordError(""));
        this.find("password-form").addEventListener("submit", event => {
            event.preventDefault();
            this.submitPassword();
        });
        client.addEventListener("cipher", ({detail}) => {
            if (this.contact?.userID !== detail.userID) return;
            this.contactCipher = detail.cipher;
            this.showCipher();
        });

        client.addEventListener("message", ({detail}) => {
            if (this.contact && [detail.senderID, detail.recipientID].includes(this.contact.userID)) {
                this.inOrder(() => this.receive(detail, true));
            }
        });
        client.addEventListener("connection", ({detail: online}) => {
            this.find("offline").textContent = connectionNotice();
            this.find("offline").hidden = online;
            //Anything sent while the connection was down is picked up here
            if (online && this.wasOffline && this.contact) this.open(this.contact);
            this.wasOffline = !online;
        });
    }

    //Decrypting takes time, so loading a chat and showing new messages wait for each other
    inOrder(task) {
        return this.queue = this.queue.then(task).catch(error => console.error(error));
    }

    resizeInput() {
        if (!this.input.offsetParent) return;  //Not on screen, so it has no height to measure
        this.input.style.height = "auto";
        this.input.style.height = `${this.input.scrollHeight}px`;
    }

    open(contact) {
        if (this.contact?.userID !== contact.userID) {
            this.choice = null;
            this.contactCipher = "AES";
        }
        this.contact = contact;
        this.client.openChat(contact.userID).then(cipher => {
            if (this.contact !== contact || !cipher) return;
            this.contactCipher = cipher;
            this.showCipher();
        });
        return this.inOrder(() => this.load(contact));
    }

    async load(contact) {
        if (this.contact !== contact) return;
        const [messages, contactKey, choice] = await Promise.all([
            this.client.api(`/get-chat-messages/${contact.userID}`), this.client.getContactKey(contact.userID),
            this.client.keyStore.getChoice(contact.userID)]);
        if (this.contact !== contact) return;  //Another chat was opened in the meantime

        this.choice = choice;
        this.theirXORMessage = null;
        this.hasXOR = messages.some(message => message.cipher === "XOR");
        this.showCipher();
        this.thread.replaceChildren();
        this.shown.clear();
        this.lastGroup = this.lastDay = null;
        await this.showEncryption(contactKey);
        for (const message of messages) {
            await this.receive(message);
            if (this.contact !== contact) return;
        }
        this.find("empty").hidden = messages.length > 0;
        for (const outgoing of this.unsent.values()) {
            if (outgoing.contactID !== contact.userID) continue;
            this.add(this.client.userID, outgoing.timestamp, outgoing.node, outgoing.cipher);
        }
    }

    //The note at the top of every chat, and a warning if the contact's key is not the one seen before
    async showEncryption(contactKey) {
        const {contact, client} = this;
        const details = this.find("encryption");
        const warning = this.find("key-warning");
        warning.hidden = true;
        details.hidden = !contactKey;
        this.find("no-key").hidden = !!contactKey;
        if (!contactKey) return;

        this.find("code").textContent = await encryptionManager.securityCode(client.keys.publicKey, contactKey);
        const seenKey = await client.keyStore.getContactKey(contact.userID);
        if (!seenKey) {
            await client.keyStore.saveContactKey(contact.userID, contactKey.n);
        } else if (seenKey !== contactKey.n) {
            warning.hidden = false;
            this.find("accept-key").onclick = async () => {
                await client.keyStore.saveContactKey(contact.userID, contactKey.n);
                warning.hidden = true;
            };
        }
    }

    //The bar that says which cipher each person sends with
    showCipher() {
        if (!this.choice) return;
        const {firstName} = this.contact;
        const [mine, theirs] = [this.choice.cipher, this.contactCipher];
        const XOR = "XOR, which is not secure";
        this.find("cipher-status").textContent = mine === theirs
            ? `You both send with ${mine === "XOR" ? XOR : mine}.`
            : `You send with ${mine === "XOR" ? XOR : mine}. ${firstName} sends with ${theirs === "XOR" ? XOR : theirs}.`;
        this.find("use-aes").setAttribute("aria-pressed", mine === "AES");
        this.find("use-xor").setAttribute("aria-pressed", mine === "XOR");

        const anyXOR = this.hasXOR || mine === "XOR" || theirs === "XOR";
        this.find("private-note").hidden = anyXOR;
        this.find("xor-note").hidden = !anyXOR;
    }

    async useAES() {
        if (!this.choice) return;
        //At once, so that a message sent straight after the click already uses AES
        this.choice = {...this.choice, cipher: "AES"};
        this.showCipher();
        await this.client.chooseCipher(this.contact.userID, "AES");
    }

    //Opens the dialog, either to choose XOR or to open messages that are locked with it
    askPassword(lockedMessage = null) {
        if (!this.choice || (!lockedMessage && this.choice.cipher === "XOR")) return;
        this.lockedMessage = lockedMessage;
        this.find("password-title").textContent = lockedMessage ? "Open XOR messages" : "Use XOR in this chat?";
        this.find("xor-warning").hidden = !!lockedMessage;
        this.find("password").value = this.readyPassword;
        this.find("password-submit").textContent = lockedMessage ? "Open" : "Use XOR";
        this.showPasswordField(!!lockedMessage || !!this.readyPassword || !this.choice.passwords.length);
        this.showPasswordError("");
        this.find("password-dialog").showModal();
    }

    showPasswordField(visible) {
        this.find("password-field").hidden = !visible;
        this.find("password").required = visible;
        this.find("change-password").hidden = visible;
        if (visible) this.find("password").focus();
    }

    showPasswordError(text) {
        this.find("password-error").textContent = text;
        this.find("password-error").hidden = !text;
        this.mismatched = false;
        if (!this.lockedMessage) this.find("password-submit").textContent = "Use XOR";
    }

    async submitPassword() {
        const {contact, client, lockedMessage} = this;
        if (!this.find("password-field").hidden) {
            const password = this.find("password").value.trim();
            if (password.length < 8) return this.showPasswordError("Use at least 8 characters.");

            //A message from the other person shows whether the password matches theirs
            const example = lockedMessage ?? this.theirXORMessage;
            try {
                if (example && !this.mismatched && !await client.opens(example, password)) {
                    if (lockedMessage) {
                        return this.showPasswordError("That password does not open this message. Check it and try again.");
                    }
                    this.showPasswordError(`${contact.firstName} last used a different password. Try again, or start using this one.`);
                    this.find("password-submit").textContent = "Use this one";
                    this.mismatched = true;
                    return;
                }
            } catch (error) {
                return this.showPasswordError("That could not be checked. Try again.");
            }
            await client.addPassword(contact.userID, password);
        }
        if (!lockedMessage) await client.chooseCipher(contact.userID, "XOR");
        this.find("password-dialog").close();
        this.find("password").value = "";
        if (this.contact === contact) await this.open(contact);
    }

    async receive(message, live = false) {
        const other = message.senderID === this.client.userID ? message.recipientID : message.senderID;
        if (this.contact?.userID !== other || this.shown.has(message.messageID)) return;
        this.shown.add(message.messageID);
        this.unsent.delete(message.clientID);
        if (message.cipher === "XOR") {
            if (message.senderID === other) this.theirXORMessage = message;
            this.hasXOR = true;
            this.showCipher();
        }
        const node = element("div", live ? "message arriving" : "message");
        try {
            const content = await this.client.decrypt(message);
            if (live) await this.beforeShowing?.(message, content);
            this.opened?.(message, content);
            this.fill(node, content);
        } catch (error) {
            this.opened?.(message, null, error);
            if (live) await this.beforeShowing?.(message, null);
            const reason = unreadableReason(error);
            if (this.addToUnreadable(message, reason)) return;
            const bubble = element("div", "bubble unreadable");
            bubble.append(element("span", "", unreadableText(reason, 1)));
            if (reason === "password") {
                const unlock = element("button", "link", "Enter password");
                unlock.onclick = () => this.askPassword(message);
                bubble.append(" ", unlock);
            }
            node.append(bubble);
            Object.assign(node.dataset, {reason, unreadable: 1});
        }
        this.add(message.senderID, message.timestamp, node, message.cipher);
    }

    //Several unreadable messages in a row from one person are shown as one
    addToUnreadable({senderID, timestamp, cipher}, reason) {
        const last = this.lastGroup?.section.lastElementChild;
        if (last?.dataset.reason !== reason || this.lastGroup.senderID !== senderID || this.lastGroup.cipher !== cipher
            || this.lastDay !== formatDay(timestamp)) return false;
        last.dataset.unreadable++;
        last.querySelector("span").textContent = unreadableText(reason, last.dataset.unreadable);
        return true;
    }

    fill(node, {text, file}) {
        const bubble = element("div", "bubble", file ? "" : text);
        node.append(bubble);
        if (!file) return;
        //The type comes from the other person, so only the expected ones are used
        const type = FILE_TYPES.includes(file.type) ? file.type : "application/octet-stream";
        const url = URL.createObjectURL(new Blob([file.data], {type}));
        const link = element("a", "file", file.name);
        link.href = url;
        link.download = file.name;
        if (type.startsWith("image/")) {
            const image = element("img");
            image.src = url;
            image.alt = file.name;
            image.onload = () => this.scrollDown();
            bubble.append(image);
        }
        bubble.append(link);
    }

    //Messages from one person within five minutes share a name, time and cipher. A new day starts with its date.
    add(senderID, timestamp, node, cipher) {
        const day = formatDay(timestamp);
        if (day !== this.lastDay) {
            this.thread.append(element("p", "day", day));
            this.lastDay = day;
            this.lastGroup = null;
        }
        const group = this.lastGroup;
        if (!group || group.senderID !== senderID || group.cipher !== cipher || timestamp - group.timestamp > GROUP_SECONDS) {
            const mine = senderID === this.client.userID;
            const section = element("section", mine ? "group mine" : "group");
            const header = element("h3");
            header.append(element("span", "hidden-label", mine ? "You" : this.contact.firstName));
            header.append(element("time", "", formatTime(timestamp)), ` ${cipher}`);
            section.append(header);
            this.thread.append(section);
            this.lastGroup = {senderID, timestamp, cipher, section};
        }
        this.lastGroup.section.append(node);
        this.find("empty").hidden = true;
        this.scrollDown();
    }

    scrollDown() {
        const area = this.find("scroll");
        area.scrollTop = area.scrollHeight;
    }

    deliver(outgoing) {
        outgoing.node = element("div", "message arriving");
        outgoing.contactID = this.contact.userID;
        outgoing.cipher = this.choice.cipher;
        outgoing.timestamp = Date.now() / 1000;
        this.fill(outgoing.node, outgoing);
        outgoing.status = element("p", "status", this.client.socket.connected ? "Sending" : "Waiting to send");
        outgoing.node.append(outgoing.status);
        this.unsent.set(outgoing.clientID, outgoing);
        this.add(this.client.userID, outgoing.timestamp, outgoing.node, outgoing.cipher);
        return this.sendAll();
    }

    //One at a time, so that messages arrive in the order they were written, even after a lost connection
    async sendAll() {
        if (this.sending) return;
        this.sending = true;
        for (let next; next = [...this.unsent.values()].find(outgoing => !outgoing.failed);) await this.attempt(next);
        this.sending = false;
    }

    async attempt(outgoing) {
        const {status} = outgoing;
        status.textContent = "Sending";
        status.classList.remove("failed");
        try {
            const {messageID} = await this.client.send(outgoing.contactID, outgoing);
            this.shown.add(messageID);
            this.unsent.delete(outgoing.clientID);
            //Only the latest message says so, to keep the page quiet
            this.thread.querySelectorAll(".status.sent").forEach(old => old.remove());
            status.textContent = "Sent";
            status.classList.add("sent");
            this.client.announce("sent");
        } catch (error) {
            if (error instanceof ConnectionError) {
                for (const {failed, status} of this.unsent.values()) if (!failed) status.textContent = "Waiting to send";
                return this.client.reconnected();
            }
            outgoing.failed = true;
            status.classList.add("failed");
            status.textContent = `Not sent. ${error.message} `;
            const retry = element("button", "link", "Try again");
            retry.onclick = () => {
                outgoing.failed = false;
                this.sendAll();
            };
            status.append(retry);
        }
        this.scrollDown();
    }

    async sendFile(input) {
        const file = input.files[0];
        input.value = "";
        const error = this.find("file-error");
        error.hidden = true;
        if (!file || !this.contact || !this.choice) return;
        if (!FILE_TYPES.includes(file.type)) {
            error.textContent = "You can send PNG, JPEG, PDF and plain text files.";
        } else if (file.size > this.maxFileBytes - 1024) {
            error.textContent = `Files can be up to ${Math.round(this.maxFileBytes / 1048576)} MB.`;
        } else {
            const data = await file.arrayBuffer();
            return this.deliver({clientID: crypto.randomUUID(), file: {name: file.name.slice(0, 200), type: file.type, data}});
        }
        error.hidden = false;
    }
}
