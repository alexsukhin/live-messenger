//Keeps this browser's keys, the last key seen for each contact, and the cipher chosen for each chat.
//https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API/Using_IndexedDB

function request(action) {
    return new Promise((resolve, reject) => {
        action.onsuccess = () => resolve(action.result);
        action.onerror = () => reject(action.error);
    });
}

function openDatabase() {
    const opening = indexedDB.open("Messenger", 3);
    opening.onupgradeneeded = ({oldVersion}) => {
        const db = opening.result;
        if (oldVersion < 2) {
            //Version 1 held extractable keys that had also been sent to the server, so they are dropped
            if (db.objectStoreNames.contains("Key")) db.deleteObjectStore("Key");
            db.createObjectStore("Key", {keyPath: "userID"});
            db.createObjectStore("Contact", {keyPath: ["userID", "contactID"]});
        }
        db.createObjectStore("Cipher", {keyPath: ["userID", "contactID"]});
    };
    return new Promise((resolve, reject) => {
        opening.onblocked = () => reject(new Error("Close your other Live Messenger tabs, then reload this one."));
        request(opening).then(db => {
            //Lets a newer version of this page upgrade the database later
            db.onversionchange = () => db.close();
            resolve(db);
        }, reject);
    });
}

//What a chat uses until its user chooses otherwise
const DEFAULT_CHOICE = {cipher: "AES", passwords: []};

export class BrowserKeyStore {
    constructor(userID) {
        this.userID = userID;
        this.db = openDatabase();
    }

    async store(name, mode = "readonly") {
        return (await this.db).transaction(name, mode).objectStore(name);
    }

    async getKeys() {
        return request((await this.store("Key")).get(this.userID));
    }

    async saveKeys({publicKey, privateKey}) {
        return request((await this.store("Key", "readwrite")).put({userID: this.userID, publicKey, privateKey}));
    }

    async getContactKey(contactID) {
        return (await request((await this.store("Contact")).get([this.userID, contactID])))?.publicKey;
    }

    async saveContactKey(contactID, publicKey) {
        return request((await this.store("Contact", "readwrite")).put({userID: this.userID, contactID, publicKey}));
    }

    //The passwords are keys that cannot be read back. The newest is first, the rest open older messages
    async getChoice(contactID) {
        return (await request((await this.store("Cipher")).get([this.userID, contactID]))) ?? DEFAULT_CHOICE;
    }

    async saveChoice(contactID, {cipher, passwords}) {
        return request((await this.store("Cipher", "readwrite"))
            .put({userID: this.userID, contactID, cipher, passwords}));
    }
}

//The demo keeps its keys in memory, so closing the page destroys them
export class MemoryKeyStore {
    contacts = new Map();
    choices = new Map();
    async getKeys() { return this.keys; }
    async saveKeys(keys) { this.keys = keys; }
    async getContactKey(contactID) { return this.contacts.get(contactID); }
    async saveContactKey(contactID, publicKey) { this.contacts.set(contactID, publicKey); }
    async getChoice(contactID) { return this.choices.get(contactID) ?? DEFAULT_CHOICE; }
    async saveChoice(contactID, choice) { this.choices.set(contactID, choice); }
}
