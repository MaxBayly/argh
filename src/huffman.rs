#[derive(Debug, Clone)]
pub struct BtypeError;

#[derive(Debug, Clone)]
pub struct NotEnoughBitsError;

pub struct BitReader<'a> {
    data: &'a [u8],
    bit_pos: usize,
}

impl<'a> BitReader<'a> {
    pub fn new(data: &'a [u8]) -> Self {
        Self { data, bit_pos: 0 }
    }

    fn read_bit(&mut self) -> Option<u8> {
        if self.bit_pos >= self.data.len() * 8 {
            return None;
        }

        let byte = self.data[self.bit_pos / 8];
        let bit = self.bit_pos % 8;

        self.bit_pos += 1;

        Some((byte >> bit) & 1)
    }
    
    // fn read_bits_dumb(&mut self, n: u16) -> Option<u16> {
    //     
    // }

    pub fn read_bits(&mut self, mut n: u16) -> Option<u16> {
        if self.bit_pos + n as usize >= self.data.len() * 8 {
            return None;
        }

        let mut byte: u8;
        let mut first_bit = 7 - (self.bit_pos % 8) as u16;
        
        let mut res: u16 = 0;
        
        while first_bit < (n - 1) {
            byte = self.data[self.bit_pos / 8];
            if first_bit == 7 {
                res <<= 8;
                res |= byte as u16;

            } else {
                res <<= n;
                res |= (byte & ((1 << (first_bit + 1)) - 1)) as u16;
            }
            self.bit_pos += (first_bit + 1) as usize;
            n -= first_bit + 1;
            first_bit = 7;
        }

        byte = self.data[self.bit_pos / 8];

        self.bit_pos += n as usize;
        // we shift till the upper bit (so lower bit + n) is in LSB
        // then bitwise AND with just the ones in the lower n positions
        // found by subtracting 1 from the next power of 2 after n
        let lower_byte = (byte >> (first_bit - (n - 1))) & ((1 << n) - 1);
        res <<= n;
        res |= lower_byte as u16;
        Some(res)
    }

    fn read_le_bits(&mut self, n: u16) -> Option<u16> {
        let mut res: u16 = 0;
        for i in 0..n {
            let bit = self.read_bit()? as u16; //todo - fix unwrap
            res |= bit << i;
        }

        Some(res)
    }

    fn read_be_bits(&mut self, n: u16) -> Option<u16> {
        let mut res: u16 = 0;
        for i in 0..n {
            let bit = self.read_bit()? as u16;
            res <<= 1;
            res |= bit;
        }

        Some(res)
    }
}

pub fn inflate(data: &Vec<u8>) -> Result<Vec<u8>, BtypeError> {
    let mut bit_reader = BitReader::new(data);

    let bfinal = bit_reader.read_bit().ok_or(BtypeError)?;
    let btype =bit_reader.read_le_bits(2).ok_or(BtypeError)?;

    println!("{}. {}", bfinal, btype);



    let decomp_block: Vec<u8> = match btype {
        // 0 => {}
        1 => inflate_fixed_huffman(&mut bit_reader),
        // 2 => {}
        // 3 => {}
        _ => return Err(BtypeError),
    };

    // let inflated = data[*cursor..*cursor + len as usize].to_vec();

    // Ok(inflated)
    Ok(decomp_block)
}

struct HuffmanTable {
    counts: Vec<u8>,
    symbols: Vec<u16>,
}

fn construct(lengths: &Vec<u8>, max_symbol: u16, max_bit_length: u8) -> HuffmanTable {
    /*
     initialise Huffman table with max_bit_length count slots
     most of the elements of `counts` will remain at 0
     (e.g. our canonical encoding only uses lengths 7, 8, 9, so 0-6
     will stay as 0)
    */
    let mut huffman = HuffmanTable {
        counts: vec![0; (max_bit_length + 1) as usize],
        symbols: vec![0; (max_symbol + 1) as usize],
    };
    /*
    iterate over every possible symbol and get their code's length from
    a precomputed table. iterate the recorded length's element in the
    counts vector
     */
    for symbol in 0..max_symbol {
        let symbol_length = lengths[symbol as usize] as usize;
        huffman.counts[symbol_length] += 1;
    }

    /*
    initialise offsets vector with max_bit_length + 1, because a code
    length of 0 makes no sense (it will go unused)
     */
    let mut offsets: Vec<u16> = vec![0; max_bit_length as usize + 1];
    offsets[1] = 0;
    for len in 1..max_bit_length as usize {
        // the next offset is equal to the current offset (which is the count of
        // preceding codes) plus the count of codes of current length
        offsets[len + 1] = offsets[len] + huffman.counts[len] as u16;
    }

    for symbol in 0..max_symbol {
        if lengths[symbol as usize] != 0 {
            // make sure the symbol actually has a code
            let length = lengths[symbol as usize] as usize;
            let offset = &mut offsets[length];
            huffman.symbols[*offset as usize] = symbol;
            *offset += 1; // the offset value must be incremented because we just inserted a symbol at the current index
        }
    }

    huffman
}
fn inflate_fixed_huffman(bit_reader: &mut BitReader) -> Vec<u8> {
    // find first code
    let max_symbol: u16 = 0b111111111;
    let mut lengths: Vec<u8> = vec![0; max_symbol as usize];
    for symbol in 0..144 {
        lengths[symbol] = 8;
    }
    for symbol in 144..256 {
        lengths[symbol] = 9;
    }
    for symbol in 256..280 {
        lengths[symbol] = 7;
    }
    for symbol in 280..288 {
        lengths[symbol] = 8;
    }

    let max_distance: u8 = 0b11111;
    //let distance_code_lengths: Vec<u8> = vec![5; max_distance as usize];

    let length_codes = construct(&lengths, max_symbol, 9);
    //let distance_codes = construct(&distance_code_lengths, max_distance as u16, 5);

    decode(&length_codes, bit_reader)
}

fn decode(length_codes: &HuffmanTable, bit_reader: &mut BitReader) -> Vec<u8> {
    let mut decoded: u16 = 0;
    let mut output: Vec<u8> = vec![];
    while decoded != 256 {
        decoded = get_symbol(bit_reader, length_codes).unwrap_or(0);
        if decoded < 256 {
            output.push(decoded as u8);
        } else if 256 < decoded && decoded <= 285 {
            let length = decode_length(decoded, bit_reader) as usize;
            let distance_code = bit_reader.read_be_bits(5).unwrap_or(0) as u8;

            let distance = decode_distance(distance_code, bit_reader) as usize;

            // go back distance bytes and copy length bytes from there
            // the deflate algorithm deliberately sets up overlaps, so bytes must be appended one
            // at a time so that you can copy bytes from past the end of the original vector
            let start = output.len() - distance;
            for i in 0..length {
                output.push(output[start + i ])
            }
        }
    }

    output
}
const LENGTH_BASE: [u16; 29] = [
    3, 4, 5, 6, 7, 8,  9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258
];
const LENGTH_EXTRA: [u16; 29] = [
    0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0
];
fn decode_length(length_code: u16, bit_reader: &mut BitReader) -> u16 {
    let i = (length_code - 257) as usize;
    LENGTH_BASE[i] + bit_reader.read_le_bits(LENGTH_EXTRA[i]).unwrap_or(0)
}

const DISTANCE_BASE: [u16; 30] = [
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577
];
const DISTANCE_EXTRA: [u16; 30] = [
    0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13
];
fn decode_distance(distance_code: u8, bit_reader: &mut BitReader) -> u16 {
    let i = distance_code as usize;
    DISTANCE_BASE[i] + bit_reader.read_le_bits(DISTANCE_EXTRA[i]).unwrap_or(0)
}

fn get_symbol(bit_reader: &mut BitReader, huffman: &HuffmanTable) -> Option<u16> {
    let mut symbol: u16 = 0;
    let mut first: u16 = 0; // first tracks the value of the smallest code of a given length
    let mut index: u16 = 0; // index tracks the offset in the symbol vector of the first code of a given length
    for bit_len in 1..16 {
        let next_bit = bit_reader.read_bit();
        match next_bit {
            None => return None,
            Some(bit) => {
                symbol |= bit as u16;
            }
        }
        // see how many codes we have at this length
        let count = huffman.counts[bit_len];
        if symbol < first + count as u16 {
            // if the code is between the first code and the maximum code of this length, we have a match
            return Some(huffman.symbols[(index + (symbol - first)) as usize]);
        } else {
            // otherwise, we set index to the start of the next length, first to the largest
            // symbol value of this length, shift first left 1 so it is at the smallest value
            // of the next length, and shift the code left 1 so it is ready to accept the
            // next bit off the data stream
            index += count as u16;
            first += count as u16;
            first <<= 1;
            symbol <<= 1;
        }
    }

    None
}

// fn inflate_uncompressed(data: &Vec<u8>, cursor: &mut usize, len: u16) -> Result<Vec<u8>, Box<dyn Error>> {
//    // let len = u16::from_le_bytes(data[*cursor..*cursor + 2].try_into()?);
//     // *cursor += 2;
//     //
//     // let nlen = u16::from_le_bytes(data[*cursor..*cursor + 2].try_into()?);
//     //
//     // *cursor += 2;
// }

enum CompressionType {
    Uncompressed,
    FixedHuffman,
    DynHuffman,
    Error,
}
