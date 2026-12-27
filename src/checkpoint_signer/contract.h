// Copyright (c) 2026, The Ombre Project
//
// All rights reserved.
//
// Redistribution and use in source and binary forms, with or without modification, are
// permitted provided that the following conditions are met:
//
// 1. Redistributions of source code must retain the above copyright notice, this list of
//    conditions and the following disclaimer.
//
// 2. Redistributions in binary form must reproduce the above copyright notice, this list
//    of conditions and the following disclaimer in the documentation and/or other
//    materials provided with the distribution.
//
// 3. Neither the name of the copyright holder nor the names of its contributors may be
//    used to endorse or promote products derived from this software without specific
//    prior written permission.
//
// THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS" AND ANY
// EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED WARRANTIES OF
// MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL
// THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
// SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO,
// PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
// INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT,
// STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF
// THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

// The contract on Algorand as its virtual machine takes it, in hex. contract.teal is the source, and
// tests/ombre/commit-3.23-check.py compares both. Whoever changes the source has to change this, too; and since nobody can
// change a contract that is there already, every signer list needs the program that its own contract was made with.

#pragma once

namespace checkpoint_signer
{
  constexpr char CONTRACT_PROGRAM[] =
    "0a31191444311b8104124431184100d1361a008004635aede61244361a011581201244361a021581081244361a0315812012"
    "4480066c61746573746435003400570820361a011244361a0217340081005b0d44361a02361a035035018100350281003503"
    "8130350434041657070149644957002031001241000c5700203401504a678101350357202834011234020835024834048101"
    "0849350481350c40ffc8340344340281030c40003380066c6174657374340134005700285067813035043404165707014964"
    "5700208128af5067340481010849350481350c40ffe2810143361a008004bda564f31244361a011581081244361a02158120"
    "1244361a031581a001124480066c6174657374361a01361a02508128af506781303504340416570701361a03340481300981"
    "200b8120588128af5067340481010849350481350c40ffd9810143";

  // what runs when an account leaves the contract. The contract lets nobody in, so this does nothing: pushint 1, return
  constexpr char CLEAR_PROGRAM[] = "0a810143";

  // both are for version 10 of the virtual machine, and the global state has this many byte slices and no numbers
  constexpr unsigned CONTRACT_BYTE_SLICES = 6;
}
