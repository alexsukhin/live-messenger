//Keeps this browser's keys, and the last key seen for each contact.
//https://developer.mozilla.org/en-US/docs/Web/API/IndexedDB_API/Using_IndexedDB

function request(action) {
    return new Promise((resolve, reject) => {
        action.onsuccess = () => resolve(action.result);
        action.onerror = () => reject(action.error);
    });
}

function openDatabase() {
    const opening = indexedDB.open("Messenger", 2);
    opening.onupgradeneeded = () => {
        const db = opening.result;
        //Version 1 held extractable keys that had also been sent to the server, so they are dropped
        if (db.objectStoreNames.contains("Key")) db.deleteObjectStore("Key");
        db.createObjectStore("Key", {keyPath: "userID"});
        db.createObjectStore("Contact", {keyPath: ["userID", "contactID"]});
    };
    return request(opening);
}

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
}

//The demo keeps its keys in memory, so closing the page destroys them
export class MemoryKeyStore {
    contacts = new Map();
    async getKeys() { return this.keys; }
    async saveKeys(keys) { this.keys = keys; }
    async getContactKey(contactID) { return this.contacts.get(contactID); }
    async saveContactKey(contactID, publicKey) { this.contacts.set(contactID, publicKey); }
}
