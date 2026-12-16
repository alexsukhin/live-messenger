//The default encryption, done in the browser with the built-in Web Crypto API. The XOR cipher is in xor.js.
//https://developer.mozilla.org/en-US/docs/Web/API/SubtleCrypto

const RSA = {name: "RSA-OAEP", hash: "SHA-256"};

class EncryptionManager {

    //The private key is made non-extractable, so no script can read it out, including this one
    async generateRSAKeyPair() {
        const keyPair = await crypto.subtle.generateKey(
            {...RSA, modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1])},
            false,
            ["encrypt", "decrypt"]
        );
        const publicKey = await crypto.subtle.exportKey("jwk", keyPair.publicKey);
        return {publicKey, privateKey: keyPair.privateKey};
    }

    generateAESKey() {
        //Extractable only so that it can be wrapped for each person
        return crypto.subtle.generateKey({name: "AES-GCM", length: 256}, true, ["encrypt", "decrypt"]);
    }

    //Encrypts the AES key so that only the owner of the RSA key can use it
    async wrapAESKey(AESKey, publicKey) {
        const RSAPublicKey = await crypto.subtle.importKey("jwk", publicKey, RSA, false, ["encrypt"]);
        const rawKey = await crypto.subtle.exportKey("raw", AESKey);
        return crypto.subtle.encrypt({name: "RSA-OAEP"}, RSAPublicKey, rawKey);
    }

    async unwrapAESKey(wrappedKey, RSAPrivateKey) {
        const rawKey = await crypto.subtle.decrypt({name: "RSA-OAEP"}, RSAPrivateKey, wrappedKey);
        return crypto.subtle.importKey("raw", rawKey, {name: "AES-GCM"}, false, ["decrypt"]);
    }

    //GCM detects any change to the content. The label is not secret, but it is checked too, so the
    //server cannot pass a message off as going the other way.
    async encryptData(data, AESKey, label) {
        const IV = crypto.getRandomValues(new Uint8Array(12));
        const additionalData = new TextEncoder().encode(label);
        const content = await crypto.subtle.encrypt({name: "AES-GCM", iv: IV, additionalData}, AESKey, data);
        return {IV, content};
    }

    decryptData(content, AESKey, IV, label) {
        const additionalData = new TextEncoder().encode(label);
        return crypto.subtle.decrypt({name: "AES-GCM", iv: IV, additionalData}, AESKey, content);
    }

    //Both people get the same digits, unless someone has swapped one of the keys
    async securityCode(publicKeyA, publicKeyB) {
        const keys = [publicKeyA.n, publicKeyB.n].sort().join(".");
        const hash = new DataView(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(keys)));
        return [0, 4, 8, 12, 16, 20, 24, 28]
            .map(offset => String(hash.getUint32(offset) % 100000).padStart(5, "0"))
            .join(" ");
    }

    //Puts the file's name and type inside the encrypted content, so the server sees neither
    packFile(name, type, data) {
        const header = new TextEncoder().encode(JSON.stringify({name, type}));
        const packed = new Uint8Array(2 + header.length + data.byteLength);
        new DataView(packed.buffer).setUint16(0, header.length);
        packed.set(header, 2);
        packed.set(new Uint8Array(data), 2 + header.length);
        return packed;
    }

    unpackFile(buffer) {
        const length = new DataView(buffer).getUint16(0);
        const {name, type} = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 2, length)));
        return {name: String(name), type: String(type), data: buffer.slice(2 + length)};
    }
}

export const encryptionManager = new EncryptionManager();
