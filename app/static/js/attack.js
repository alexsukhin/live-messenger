//What someone running the server could do to a stored message without its key or password.
//Only the demo uses this. Both ciphers get the best attack there is against them, changing one character.

const XOR_CHECK_SIZE = 32;
const BLOCK_SIZE = 16;
const GCM_TAG_SIZE = 16;

export function changeOneCharacter(content, cipher, position) {
    const changed = new Uint8Array(content).slice();
    //Only the low bits, so a letter usually becomes a nearby letter
    const difference = 1 + crypto.getRandomValues(new Uint8Array(1))[0] % 7;

    if (cipher === "XOR") {
        //Each encrypted block is also mixed into the next one. Making the same change in every later block
        //cancels that out, so only one character of the message is different.
        for (let i = XOR_CHECK_SIZE + position % BLOCK_SIZE; i < changed.length; i += BLOCK_SIZE) changed[i] ^= difference;
    } else {
        changed[position % (changed.length - GCM_TAG_SIZE)] ^= difference;
    }
    return changed.buffer;
}
