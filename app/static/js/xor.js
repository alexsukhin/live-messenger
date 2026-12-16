//The XOR cipher I wrote for the NEA: XOR in CBC mode, with a key made from a shared password.
//It is here to show how a block cipher mode works. It is NOT secure, and the README explains why.

const BLOCK_SIZE = 16;
const CHECK_SIZE = 32;

const textEncoder = new TextEncoder();

export class WrongPasswordError extends Error {}

class XORManager {

    //Keeps the password as a key that no script can read back. It never leaves the browser.
    importPassword(password) {
        //The same password typed on two different keyboards should match
        const arrayPassword = textEncoder.encode(password.trim().normalize("NFKC"));
        return crypto.subtle.importKey("raw", arrayPassword, "PBKDF2", false, ["deriveBits"]);
    }

    //Derives the XOR key from the password and the message's salt. A separate part of the output is used
    //to check the password, so working out the XOR key does not reveal it.
    async deriveXORKey(password, salt) {
        const derived = await crypto.subtle.deriveBits(
            {name: "PBKDF2", salt, iterations: 1000, hash: "SHA-256"}, password, 512);
        return {
            XORKey: new Uint8Array(derived, 0, BLOCK_SIZE),
            checkKey: await crypto.subtle.importKey(
                "raw", derived.slice(32), {name: "HMAC", hash: "SHA-256"}, false, ["sign", "verify"]),
        };
    }

    //Pad using PKCS#7 padding: every added byte holds the number of bytes added
    padUint8Array(Uint8Data) {
        const padLength = BLOCK_SIZE - (Uint8Data.length % BLOCK_SIZE);
        const padData = new Uint8Array(Uint8Data.length + padLength);
        padData.set(Uint8Data);
        padData.fill(padLength, Uint8Data.length);
        return padData;
    }

    unpadUint8Array(padData) {
        const padLength = padData[padData.length - 1];
        const originalLength = padData.length - padLength;
        if (padLength < 1 || padLength > BLOCK_SIZE || padData.subarray(originalLength).some(byte => byte !== padLength)) {
            throw new Error("The padding is not valid.");
        }
        return padData.slice(0, originalLength);
    }

    XORCipher(Uint8Data, Uint8Key) {
        const result = new Uint8Array(Uint8Data.length);
        for (let i = 0; i < Uint8Data.length; i++) {
            //The modulo repeats the key if it is shorter than the data
            result[i] = Uint8Data[i] ^ Uint8Key[i % Uint8Key.length];
        }
        return result;
    }

    CBCEncrypt(plaintext, XORKey, IV) {
        const Uint8Data = this.padUint8Array(plaintext);
        const result = new Uint8Array(Uint8Data.length);
        let previousBlock = IV;

        for (let i = 0; i < Uint8Data.length; i += BLOCK_SIZE) {
            const currentBlock = Uint8Data.subarray(i, i + BLOCK_SIZE);
            //XORs the block with the IV on the first run, then with the previous encrypted block
            const XORBlock = this.XORCipher(currentBlock, previousBlock);
            const encryptedBlock = this.XORCipher(XORBlock, XORKey);
            result.set(encryptedBlock, i);
            previousBlock = encryptedBlock;
        }
        return result;
    }

    CBCDecrypt(ciphertext, XORKey, IV) {
        const result = new Uint8Array(ciphertext.length);
        let previousBlock = IV;

        for (let i = 0; i < ciphertext.length; i += BLOCK_SIZE) {
            const currentBlock = ciphertext.subarray(i, i + BLOCK_SIZE);
            const decryptedBlock = this.XORCipher(currentBlock, XORKey);
            //XORs the block with the IV on the first run, then with the previous encrypted block
            result.set(this.XORCipher(decryptedBlock, previousBlock), i);
            previousBlock = currentBlock;
        }
        return this.unpadUint8Array(result);
    }

    //What the password check covers: the salt, and who sent what kind of message to whom. It does not cover
    //the ciphertext, because this cipher never protected against changes. AES-GCM does that.
    checkedData(salt, label) {
        return new Blob([salt, textEncoder.encode(label)]).arrayBuffer();
    }

    //About 1 wrong password in 256 still leaves padding that looks right, so padding cannot show whether a
    //password was correct. An HMAC-SHA-256 made with the password goes in front of the ciphertext instead.
    async encryptData(data, password, label) {
        const salt = crypto.getRandomValues(new Uint8Array(BLOCK_SIZE));
        const IV = crypto.getRandomValues(new Uint8Array(BLOCK_SIZE));
        const {XORKey, checkKey} = await this.deriveXORKey(password, salt);

        const ciphertext = this.CBCEncrypt(new Uint8Array(data), XORKey, IV);
        const check = await crypto.subtle.sign("HMAC", checkKey, await this.checkedData(salt, label));

        const content = new Uint8Array(CHECK_SIZE + ciphertext.length);
        content.set(new Uint8Array(check));
        content.set(ciphertext, CHECK_SIZE);
        return {salt, IV, content: content.buffer};
    }

    async decryptData(content, password, IV, salt, label) {
        const {XORKey, checkKey} = await this.deriveXORKey(password, salt);
        const check = new Uint8Array(content, 0, CHECK_SIZE);
        const ciphertext = new Uint8Array(content, CHECK_SIZE);

        const correct = await crypto.subtle.verify("HMAC", checkKey, check, await this.checkedData(salt, label));
        if (!correct) throw new WrongPasswordError("That password does not open this message.");
        return this.CBCDecrypt(ciphertext, XORKey, new Uint8Array(IV)).buffer;
    }
}

export const xorManager = new XORManager();
