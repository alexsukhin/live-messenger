//The ciphers, and how a browser chooses between them. Run with: bun test
import {beforeEach, expect, test} from "bun:test";

//The least a browser needs to have for the app's own scripts to load outside one
globalThis.window = globalThis;
globalThis.document = {querySelector: () => ({content: "csrf"})};

const {xorManager, WrongPasswordError} = await import("../app/static/js/xor.js");
const {ChangedMessageError, ChatClient} = await import("../app/static/js/chat.js");
const {changeOneCharacter} = await import("../app/static/js/attack.js");
const {api, ConnectionError} = await import("../app/static/js/functions.js");
const {MemoryKeyStore} = await import("../app/static/js/indexeddb.js");

const encode = text => new TextEncoder().encode(text);
const decode = data => new TextDecoder().decode(data);
const hex = data => Buffer.from(data).toString("hex");
const pattern = seed => Uint8Array.from({length: 16}, (_, i) => (i * seed + seed) % 256);
const random = size => crypto.getRandomValues(new Uint8Array(size));

const PASSWORD = "canal bridge 7";


//Made by running the 2023 code unchanged, with the same password, salt and IV
test("the cipher gives the same output as the original", async () => {
    const password = await xorManager.importPassword("shared secret");
    const {XORKey} = await xorManager.deriveXORKey(password, pattern(7));
    expect(hex(XORKey)).toBe("947a082c89e427134ceb710bcc77b6a5");
    expect(hex(xorManager.CBCEncrypt(encode("Meet me at the bridge at six"), XORKey, pattern(13))))
        .toBe("d4054a6ce8c7195b581ddee30da455173216262704035f3c3485c690c5d7e7b6");
    expect(hex(xorManager.CBCEncrypt(encode("exactly 16 bytes"), XORKey, pattern(13))))
        .toBe("fc184e7bbcc6055b085fdef51cb51006787256472532325854a4bfeec0d2b6b3");
});

test("every length comes back unchanged", () => {
    for (const size of [0, 1, 15, 16, 17, 31, 32, 1000]) {
        const [data, key, IV] = [random(size), random(16), random(16)];
        const encrypted = xorManager.CBCEncrypt(data, key, IV);
        expect(encrypted.length % 16).toBe(0);
        expect(hex(xorManager.CBCDecrypt(encrypted, key, IV))).toBe(hex(data));
    }
});

test("bad padding is refused", () => {
    for (const ending of [[0], [17], [3, 2], [1, 3, 3]]) {
        const block = new Uint8Array(16).fill(9);
        block.set(ending, 16 - ending.length);
        expect(() => xorManager.unpadUint8Array(block)).toThrow();
    }
});

test("a wrong password is always noticed, which padding alone would not do", async () => {
    const password = await xorManager.importPassword(PASSWORD);
    const {content, IV, salt} = await xorManager.encryptData(encode("hello"), password, "1>2:text");
    let paddingLookedRight = 0;
    for (let i = 0; i < 2000; i++) {
        const wrong = await xorManager.importPassword(`wrong password ${i}`);
        await expect(xorManager.decryptData(content, wrong, IV, salt, "1>2:text")).rejects.toThrow(WrongPasswordError);
        const {XORKey} = await xorManager.deriveXORKey(wrong, salt);
        try { xorManager.CBCDecrypt(new Uint8Array(content, 32), XORKey, IV); paddingLookedRight++; } catch {}
    }
    expect(paddingLookedRight).toBeGreaterThan(0);
});

test("a changed XOR message opens as something else, with no warning", async () => {
    const password = await xorManager.importPassword(PASSWORD);
    const {content, IV, salt} = await xorManager.encryptData(encode("Pay Bob 100 pounds on Friday"), password, "1>2:text");
    //The same change in every block from the first on cancels out in all but the first
    const changed = new Uint8Array(content);
    for (let i = 32 + 8; i < changed.length; i += 16) changed[i] ^= "1".charCodeAt() ^ "9".charCodeAt();
    expect(decode(await xorManager.decryptData(changed.buffer, password, IV, salt, "1>2:text")))
        .toBe("Pay Bob 900 pounds on Friday");
});

test("the password check itself cannot be changed or moved", async () => {
    const password = await xorManager.importPassword(PASSWORD);
    const {content, IV, salt} = await xorManager.encryptData(encode("hello"), password, "1>2:text");
    const flip = (data, at) => { const copy = new Uint8Array(data).slice(); copy[at] ^= 1; return copy; };
    for (const changed of [
        [flip(content, 0).buffer, IV, salt, "1>2:text"], [content, IV, flip(salt, 3), "1>2:text"],
        [content, IV, salt, "2>1:text"],
    ]) {
        const [data, newIV, newSalt, label] = changed;
        await expect(xorManager.decryptData(data, password, newIV, newSalt, label)).rejects.toThrow(WrongPasswordError);
    }
    expect(decode(await xorManager.decryptData(content, password, IV, salt, "1>2:text"))).toBe("hello");
});

//The weakness that the README describes
test("knowing 16 characters of an XOR message gives away the rest", async () => {
    const password = await xorManager.importPassword(PASSWORD);
    const secret = "Dear Bob, the spare key is under the blue pot by the door.";
    const {content, IV} = await xorManager.encryptData(encode(secret), password, "1>2:text");
    const ciphertext = new Uint8Array(content, 32);
    const stolenKey = xorManager.XORCipher(xorManager.XORCipher(encode("Dear Bob, the sp"), IV), ciphertext.slice(0, 16));
    expect(decode(xorManager.CBCDecrypt(ciphertext, stolenKey, IV))).toBe(secret);
});


//Two browsers and a server that writes down everything it is sent
let ann, ben, seen, stored, publicKeys;

function browser(userID, otherID) {
    const client = new ChatClient({userID, keyStore: new MemoryKeyStore()});
    client.api = async (path, {body} = {}) => {
        if (body) seen.push(JSON.stringify(body));
        if (path.startsWith("/get-RSA-public-key")) return publicKeys[path.split("/").pop()] ?? null;
        if (path === "/update-RSA-public-key") publicKeys[userID] = body.publicKey;
        if (path.startsWith("/insert-session")) {
            stored.sessions.push(body);
            return {sessionID: stored.sessions.length - 1};
        }
    };
    const emit = async (event, ...args) => {
        seen.push(event, ...args.map(arg => JSON.stringify(arg)));
        if (event === "open-chat") return {ok: true, cipher: "AES", contactCipher: stored.contactCipher};
        if (event !== "message") return {ok: true};
        const [packet] = args;
        if (packet.content instanceof ArrayBuffer) seen.push(hex(packet.content), Buffer.from(packet.content).toString("latin1"));
        stored.messages.push({...packet, senderID: userID, recipientID: otherID, messageID: stored.messages.length});
        return {ok: true, messageID: stored.messages.length - 1};
    };
    globalThis.io = () => ({on() {}, emit, emitWithAck: emit, connected: true, timeout: () => ({emitWithAck: emit})});
    return client;
}

function received(reader, message) {
    const side = reader.userID === message.senderID ? "senderEncryptedAESKey" : "recipientEncryptedAESKey";
    return {...message, encryptedAESKey: stored.sessions[message.sessionID][side]};
}

const send = (from, to, cipher, rest) => from.send(to, {clientID: crypto.randomUUID(), cipher, ...rest});

beforeEach(async () => {
    [seen, stored, publicKeys] = [[], {sessions: [], messages: [], contactCipher: "AES"}, {}];
    globalThis.fetch = async path => new Response(stored.messages[path.split("/").pop()].content);
    ann = browser(1, 2);
    await ann.start();
    ben = browser(2, 1);
    await ben.start();
});

test("old messages still open after switching back and forth", async () => {
    for (const client of [ann, ben]) await client.addPassword(client === ann ? 2 : 1, PASSWORD);
    const file = {name: "plan.txt", type: "text/plain", data: encode("the plan").buffer};
    await send(ann, 2, "AES", {text: "first"});
    await send(ann, 2, "XOR", {text: "second"});
    await send(ann, 2, "XOR", {file});
    await send(ann, 2, "AES", {file});
    expect(stored.messages.map(message => message.cipher)).toEqual(["AES", "XOR", "XOR", "AES"]);
    for (const reader of [ann, ben]) {
        const contents = await Promise.all(stored.messages.map(message => reader.decrypt(received(reader, message))));
        expect(contents.slice(0, 2)).toEqual([{text: "first"}, {text: "second"}]);
        for (const {file: opened} of contents.slice(2)) {
            expect([opened.name, opened.type, decode(opened.data)]).toEqual(["plan.txt", "text/plain", "the plan"]);
        }
    }
});

test("messages from before a password change still open", async () => {
    await ann.addPassword(2, PASSWORD);
    await send(ann, 2, "XOR", {text: "old"});
    await ann.addPassword(2, "a newer password");
    await send(ann, 2, "XOR", {text: "new"});
    for (const [index, text] of ["old", "new"].entries()) {
        expect(await ann.decrypt(received(ann, stored.messages[index]))).toEqual({text});
    }
});

test("a missing or wrong password can be put right", async () => {
    await ann.addPassword(2, PASSWORD);
    await send(ann, 2, "XOR", {text: "hello"});
    const message = received(ben, stored.messages[0]);
    await expect(ben.decrypt(message)).rejects.toThrow(WrongPasswordError);
    await ben.addPassword(1, "not the password");
    await expect(ben.decrypt(message)).rejects.toThrow(WrongPasswordError);
    expect(await ben.opens(message, "still not it")).toBe(false);
    expect(await ben.opens(message, ` ${PASSWORD} `)).toBe(true);
    await ben.addPassword(1, PASSWORD);
    expect(await ben.decrypt(message)).toEqual({text: "hello"});
});

test("a changed AES message is refused", async () => {
    await send(ann, 2, "AES", {text: "Pay Bob 100 pounds"});
    const message = received(ben, stored.messages[0]);
    const changed = Buffer.from(message.content, "base64");
    changed[8] ^= 8;
    await expect(ben.decrypt({...message, content: changed.toString("base64")})).rejects.toThrow(ChangedMessageError);
    expect(await ben.decrypt(message)).toEqual({text: "Pay Bob 100 pounds"});
});

test("the demo's attack gets past XOR and not past AES", async () => {
    for (const client of [ann, ben]) await client.addPassword(client === ann ? 2 : 1, PASSWORD);
    const text = "Are you still free on Friday, or is Saturday better?";
    for (const cipher of ["AES", "XOR"]) {
        await send(ann, 2, cipher, {text});
        const message = received(ben, stored.messages.at(-1));
        for (const position of [0, 1, 5]) {
            const changed = changeOneCharacter(Buffer.from(message.content, "base64"), cipher, position);
            const opening = ben.decrypt({...message, content: Buffer.from(changed).toString("base64")});
            if (cipher === "AES") {
                await expect(opening).rejects.toThrow(ChangedMessageError);
            } else {
                const opened = (await opening).text;
                expect([...opened].flatMap((letter, i) => letter === text[i] ? [] : [i])).toEqual([position]);
            }
        }
    }
});

test("the server cannot switch a browser to XOR", async () => {
    stored.contactCipher = "XOR";
    expect(await ann.openChat(2)).toBe("XOR");
    expect((await ann.keyStore.getChoice(2)).cipher).toBe("AES");
    await ann.addPassword(2, PASSWORD);  //Opening someone's XOR messages does not switch either
    expect((await ann.keyStore.getChoice(2)).cipher).toBe("AES");
    await ann.chooseCipher(2, "XOR");
    expect((await ann.keyStore.getChoice(2)).cipher).toBe("XOR");
});

test("the server is never sent the password, or anything made from it alone", async () => {
    await ann.addPassword(2, PASSWORD);
    await ann.chooseCipher(2, "XOR");
    await send(ann, 2, "XOR", {text: "hello"});
    await send(ann, 2, "XOR", {file: {name: "a.txt", type: "text/plain", data: encode("hi").buffer}});
    const password = await xorManager.importPassword(PASSWORD);
    await expect(crypto.subtle.exportKey("raw", password)).rejects.toThrow();

    const secrets = [encode(PASSWORD), new Uint8Array(await crypto.subtle.digest("SHA-256", encode(PASSWORD)))];
    for (const {salt} of stored.messages) {
        const bits = await crypto.subtle.deriveBits({
            name: "PBKDF2", salt: Buffer.from(salt, "base64"), iterations: 1000, hash: "SHA-256"}, password, 512);
        secrets.push(new Uint8Array(bits, 0, 16), new Uint8Array(bits, 32));
    }
    const everything = seen.join("\n");
    expect(everything).toContain("choose-cipher");
    for (const secret of secrets) {
        for (const form of ["hex", "base64", "latin1"]) {
            expect(everything).not.toContain(Buffer.from(secret).toString(form).replace(/=+$/, ""));
        }
    }
});

test("calls wait for a server that is waking up, and posts are only repeated when that is safe", async () => {
    const replies = [
        () => { throw new TypeError("no connection"); },
        () => new Response("<html>Service waking up</html>", {status: 503}),
        () => new Response(JSON.stringify({error: "The database is waking up.", retry: true}), {status: 503}),
        () => new Response("null"),
    ];
    const pause = globalThis.setTimeout;
    globalThis.setTimeout = task => pause(task, 0);
    try {
        let calls = 0;
        globalThis.fetch = async () => replies[calls++]();
        expect(await api("/get-RSA-public-key/2")).toBe(null);
        expect(calls).toBe(4);
        calls = 0;
        await expect(api("/insert-session/2", {method: "POST", body: {}})).rejects.toThrow(ConnectionError);
        expect(calls).toBe(1);
    } finally {
        globalThis.setTimeout = pause;
    }
});

test("a message with no reply is sent again as the same message", async () => {
    const outgoing = {clientID: crypto.randomUUID(), cipher: "AES", text: "hello"};
    const working = ann.socket.timeout;
    ann.socket.timeout = () => ({emitWithAck: async () => { throw new Error("timed out"); }});
    await expect(ann.send(2, outgoing)).rejects.toThrow(ConnectionError);
    const first = JSON.stringify(outgoing.packet);
    ann.socket.connected = false;
    await expect(ann.send(2, outgoing)).rejects.toThrow(ConnectionError);
    Object.assign(ann.socket, {connected: true, timeout: working});
    await ann.send(2, outgoing);
    expect(JSON.stringify(outgoing.packet)).toBe(first);
    expect(stored.messages.length).toBe(1);
});
