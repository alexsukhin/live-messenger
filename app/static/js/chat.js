import {api, arrayBuffertoBase64, Base64toArrayBuffer, element, formatDay, formatTime} from "./functions.js";
import {encryptionManager} from "./encryption.js";

const FILE_TYPES = ["text/plain", "application/pdf", "image/png", "image/jpeg"];
const GROUP_SECONDS = 5 * 60;

const label = (senderID, recipientID, dataFormat) => `${senderID}>${recipientID}:${dataFormat}`;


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
        this.socket.on("connect", () => this.announce("connection", true));
        this.socket.on("disconnect", reason => {
            this.announce("connection", false);
            //The server closes every connection when a password changes. Those still logged in come back,
            //after a moment for another tab to receive the new login cookie
            if (reason === "io server disconnect") setTimeout(() => this.socket.connect(), 1000);
        });
        this.socket.on("connect_error", () => {
            if (!this.socket.active) this.announce("refused");
        });
    }

    announce(type, detail) {
        this.dispatchEvent(new CustomEvent(type, {detail}));
    }

    async publishKey() {
        await this.api("/update-RSA-public-key", {method: "POST", body: {publicKey: this.keys.publicKey}});
        this.replaced = false;
        this.sessions.clear();
    }

    openChat(contactID) {
        this.socket.emit("open-chat", contactID);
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
        if (!outgoing.packet) {
            const {sessionID, AESKey} = await this.getSession(contactID);
            const data = outgoing.file
                ? encryptionManager.packFile(outgoing.file.name, outgoing.file.type, outgoing.file.data)
                : new TextEncoder().encode(outgoing.text);
            const dataFormat = outgoing.file ? "file" : "text";
            const {IV, content} = await encryptionManager.encryptData(
                data, AESKey, label(this.userID, contactID, dataFormat));
            outgoing.packet = {
                sessionID, dataFormat, clientID: outgoing.clientID, IV: arrayBuffertoBase64(IV),
                content: outgoing.file ? content : arrayBuffertoBase64(content),
            };
        }
        const reply = await this.socket.timeout(10000).emitWithAck("message", outgoing.packet)
            .catch(() => { throw new Error("No connection."); });
        if (reply.error) throw new Error(reply.error);
        return reply;
    }

    async decrypt(message) {
        if (!this.AESKeys.has(message.sessionID)) {
            this.AESKeys.set(message.sessionID, await encryptionManager.unwrapAESKey(
                Base64toArrayBuffer(message.encryptedAESKey), this.keys.privateKey));
        }
        let content;
        if (message.dataFormat === "file") {
            const headers = this.token ? {"X-Demo-Token": this.token} : {};
            const response = await fetch(`/get-file/${message.messageID}`, {headers});
            if (!response.ok) throw new TypeError("The file could not be downloaded");
            content = await response.arrayBuffer();
        } else {
            content = Base64toArrayBuffer(message.content);
        }
        const data = await encryptionManager.decryptData(
            content, this.AESKeys.get(message.sessionID), Base64toArrayBuffer(message.IV),
            label(message.senderID, message.recipientID, message.dataFormat));
        return message.dataFormat === "file"
            ? {file: encryptionManager.unpackFile(data)}
            : {text: new TextDecoder().decode(data)};
    }
}


//One conversation on the page: the messages and the box to write in.
export class ChatView {

    constructor(root, client, {maxFileBytes}) {
        this.client = client;
        this.maxFileBytes = maxFileBytes;
        this.find = role => root.querySelector(`[data-role=${role}]`);
        this.thread = this.find("thread");
        this.input = this.find("input");
        this.unsent = new Map();
        this.shown = new Set();
        this.queue = Promise.resolve();

        this.find("composer").addEventListener("submit", event => {
            event.preventDefault();
            const text = this.input.value.trim();
            if (!text || !this.contact) return;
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

        client.addEventListener("message", ({detail}) => {
            if (this.contact && [detail.senderID, detail.recipientID].includes(this.contact.userID)) {
                this.inOrder(() => this.receive(detail, true));
            }
        });
        client.addEventListener("connection", ({detail: online}) => {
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
        if (this.contact?.userID !== contact.userID) this.unsent.clear();
        this.contact = contact;
        this.client.openChat(contact.userID);
        return this.inOrder(() => this.load(contact));
    }

    async load(contact) {
        if (this.contact !== contact) return;
        const [messages, contactKey] = await Promise.all([
            this.client.api(`/get-chat-messages/${contact.userID}`), this.client.getContactKey(contact.userID)]);
        if (this.contact !== contact) return;  //Another chat was opened in the meantime

        this.thread.replaceChildren();
        this.shown.clear();
        this.lastGroup = this.lastDay = null;
        await this.showEncryption(contactKey);
        for (const message of messages) {
            await this.receive(message);
            if (this.contact !== contact) return;
        }
        this.find("empty").hidden = messages.length > 0;
        for (const outgoing of this.unsent.values()) this.add(this.client.userID, outgoing.timestamp, outgoing.node);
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

    async receive(message, live = false) {
        const other = message.senderID === this.client.userID ? message.recipientID : message.senderID;
        if (this.contact?.userID !== other || this.shown.has(message.messageID)) return;
        this.shown.add(message.messageID);
        this.unsent.delete(message.clientID);
        const node = element("div", live ? "message arriving" : "message");
        try {
            const content = await this.client.decrypt(message);
            if (live) await this.beforeShowing?.(message, content);
            this.fill(node, content);
        } catch (error) {
            //fetch reports a lost connection as a TypeError, anything else means the content did not decrypt
            const failedDownload = error instanceof TypeError;
            if (!failedDownload && this.addToUnreadable(message)) return;
            node.append(element("div", "bubble unreadable", failedDownload
                ? "This file could not be downloaded. Reload the page to try again."
                : "This message can't be opened in this browser."));
            if (!failedDownload) node.dataset.unreadable = 1;
        }
        this.add(message.senderID, message.timestamp, node);
    }

    //Several unreadable messages in a row from one person are shown as one
    addToUnreadable({senderID, timestamp}) {
        const last = this.lastGroup?.section.lastElementChild;
        if (!last?.dataset.unreadable || this.lastGroup.senderID !== senderID || this.lastDay !== formatDay(timestamp)) {
            return false;
        }
        last.dataset.unreadable++;
        last.firstChild.textContent = `${last.dataset.unreadable} messages can't be opened in this browser.`;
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

    //Messages from one person within five minutes share a name and time. A new day starts with its date.
    add(senderID, timestamp, node) {
        const day = formatDay(timestamp);
        if (day !== this.lastDay) {
            this.thread.append(element("p", "day", day));
            this.lastDay = day;
            this.lastGroup = null;
        }
        const group = this.lastGroup;
        if (!group || group.senderID !== senderID || timestamp - group.timestamp > GROUP_SECONDS) {
            const mine = senderID === this.client.userID;
            const section = element("section", mine ? "group mine" : "group");
            const header = element("h3");
            header.append(element("span", "hidden-label", mine ? "You" : this.contact.firstName));
            header.append(element("time", "", formatTime(timestamp)));
            section.append(header);
            this.thread.append(section);
            this.lastGroup = {senderID, timestamp, section};
        }
        this.lastGroup.section.append(node);
        this.find("empty").hidden = true;
        this.scrollDown();
    }

    scrollDown() {
        const area = this.find("scroll");
        area.scrollTop = area.scrollHeight;
    }

    async deliver(outgoing) {
        if (!outgoing.node) {
            outgoing.node = element("div", "message arriving");
            outgoing.contactID = this.contact.userID;
            outgoing.timestamp = Date.now() / 1000;
            this.fill(outgoing.node, outgoing);
            outgoing.status = element("p", "status");
            outgoing.node.append(outgoing.status);
            this.unsent.set(outgoing.clientID, outgoing);
            this.add(this.client.userID, outgoing.timestamp, outgoing.node);
        }
        outgoing.status.textContent = "Sending";
        outgoing.status.classList.remove("failed");
        try {
            const {messageID} = await this.client.send(outgoing.contactID, outgoing);
            this.shown.add(messageID);
            this.unsent.delete(outgoing.clientID);
            //Only the latest message says so, to keep the page quiet
            this.thread.querySelectorAll(".status.sent").forEach(status => status.remove());
            outgoing.status.textContent = "Sent";
            outgoing.status.classList.add("sent");
            this.client.announce("sent");
        } catch (error) {
            outgoing.status.classList.add("failed");
            outgoing.status.textContent = `Not sent. ${error.message} `;
            const retry = element("button", "link", "Try again");
            retry.onclick = () => this.deliver(outgoing);
            outgoing.status.append(retry);
        }
        this.scrollDown();
    }

    async sendFile(input) {
        const file = input.files[0];
        input.value = "";
        const error = this.find("file-error");
        error.hidden = true;
        if (!file || !this.contact) return;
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
