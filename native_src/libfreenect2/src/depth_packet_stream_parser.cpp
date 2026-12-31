/* Modified for KinectTrace distribution, 2026: this notice was added. Earlier upstream changes to this file have not been independently established. */
/*
 * This file is part of the OpenKinect Project. http://www.openkinect.org
 *
 * Copyright (c) 2014 individual OpenKinect contributors. See the CONTRIB file
 * for details.
 *
 * This code is licensed to you under the terms of the Apache License, version
 * 2.0, or, at your option, the terms of the GNU General Public License,
 * version 2.0. See the APACHE20 and GPL2 files for the text of the licenses,
 * or the following URLs:
 * http://www.apache.org/licenses/LICENSE-2.0
 * http://www.gnu.org/licenses/gpl-2.0.txt
 *
 * If you redistribute this file in source form, modified or unmodified, you
 * may:
 *   1) Leave this header intact and distribute it under the same terms,
 *      accompanying it with the APACHE20 and GPL20 files, or
 *   2) Delete the Apache 2.0 clause and accompany it with the GPL2 file, or
 *   3) Delete the GPL v2 clause and accompany it with the APACHE20 file
 * In all cases you must keep the copyright notice intact and include a copy
 * of the CONTRIB file.
 *
 * Binary distributions must follow the binary distribution requirements of
 * either License.
 */

/** @file depth_packet_stream_parser.cpp Parser for getting packets from the depth stream. */

#include <libfreenect2/depth_packet_stream_parser.h>
#include <libfreenect2/logging.h>
#include <libfreenect2/timing.h>
#include <memory.h>
#include <stdlib.h>

namespace libfreenect2
{

DepthPacketStreamParser::DepthPacketStreamParser()
    : processor_(noopProcessor<DepthPacket>()), processed_packets_(UINT32_MAX),
      current_sequence_(0), current_subsequence_(0), current_timestamp_(0),
      current_arrival_timestamp_us_(0), work_buffer_arrival_timestamp_us_(0),
      sequence_started_(false), null_buffer_logged_(false), assembly_journal_(NULL),
      assembly_journal_failed_(false), copied_subsequence_mask_(0),
      last_subsequence_arrival_us_(0)
{
  size_t single_image = 512 * 424 * 11 / 8;
  buffer_size_ = 10 * single_image;

  processor_->allocateBuffer(packet_, buffer_size_);

  work_buffer_.data = new unsigned char[single_image];
  work_buffer_.capacity = single_image;
  work_buffer_.length = 0;

  // Opt-in, single-writer journal. Disabled by default: no file I/O or
  // formatting on the normal capture path unless explicitly requested.
  const char* journal_path = getenv("KINECTTRACE_DEPTH_ASSEMBLY_JSONL");
  if (journal_path != NULL && journal_path[0] != '\0')
  {
    assembly_journal_ = fopen(journal_path, "wx"); // refuse existing evidence
    if (assembly_journal_ == NULL)
    {
      assembly_journal_failed_ = true;
      LOG_ERROR << "KINECTTRACE_DEPTH_ASSEMBLY_JOURNAL_OPEN_FAILED path=" << journal_path;
    }
    else
    {
      setvbuf(assembly_journal_, NULL, _IOFBF, 64 * 1024);
      LOG_INFO << "KINECTTRACE_DEPTH_ASSEMBLY_JOURNAL_ENABLED path=" << journal_path;
    }
  }
}

DepthPacketStreamParser::~DepthPacketStreamParser()
{
  processor_->releaseBuffer(packet_);
  delete[] work_buffer_.data;
  if (assembly_journal_ != NULL)
  {
    if (fclose(assembly_journal_) != 0)
      LOG_ERROR << "KINECTTRACE_DEPTH_ASSEMBLY_JOURNAL_CLOSE_FAILED";
  }
}

void DepthPacketStreamParser::recordAssembly(uint32_t next_sequence,
                                             uint64_t detection_us,
                                             bool processor_ready, bool forwarded)
{
  if (assembly_journal_ == NULL || assembly_journal_failed_)
    return;

  // This records *completed subpacket assembly* by depth sequence, not a
  // packet-to-frame USB join. The callback does not carry a USB packet ID.
  const int written = fprintf(assembly_journal_,
      "{\"schema\":\"kinecttrace_depth_assembly_v1\","
      "\"event\":\"sequence_transition\","
      "\"depth_sequence\":%u,\"next_depth_sequence\":%u,"
      "\"subsequence_mask\":%u,\"copied_subsequence_mask\":%u,"
      "\"device_timestamp\":%u,"
      "\"first_arrival_monotonic_us\":%llu,"
      "\"last_arrival_monotonic_us\":%llu,"
      "\"detection_monotonic_us\":%llu,"
      "\"processor_ready\":%s,\"forwarded\":%s,"
      "\"usb_packet_join\":\"NOT_AVAILABLE_AT_PARSER_CALLBACK\"}\n",
      current_sequence_, next_sequence, current_subsequence_,
      copied_subsequence_mask_, current_timestamp_,
      static_cast<unsigned long long>(current_arrival_timestamp_us_),
      static_cast<unsigned long long>(last_subsequence_arrival_us_),
      static_cast<unsigned long long>(detection_us),
      processor_ready ? "true" : "false", forwarded ? "true" : "false");
  if (written < 0 || ferror(assembly_journal_))
  {
    assembly_journal_failed_ = true;
    LOG_ERROR << "KINECTTRACE_DEPTH_ASSEMBLY_JOURNAL_WRITE_FAILED";
  }
}

void DepthPacketStreamParser::setPacketProcessor(libfreenect2::BaseDepthPacketProcessor* processor)
{
  processor_->releaseBuffer(packet_);
  processor_ = (processor != 0) ? processor : noopProcessor<DepthPacket>();
  processor_->allocateBuffer(packet_, buffer_size_);
  null_buffer_logged_ = false;
}

void DepthPacketStreamParser::onDataReceived(unsigned char* buffer, size_t in_length,
                                             uint64_t arrival_timestamp_us)
{
  if (packet_.memory == NULL || packet_.memory->data == NULL)
  {
    // Log the diagnosis once instead of spamming at USB transfer rate.
    if (!null_buffer_logged_)
    {
      LOG_ERROR << "Packet buffer is NULL. The depth packet processor could "
                   "not provide a buffer, usually because the selected "
                   "pipeline failed to initialize; check errors above and "
                   "try another pipeline (e.g. LIBFREENECT2_PIPELINE=cpu).";
      null_buffer_logged_ = true;
    }
    return;
  }
  Buffer& wb = work_buffer_;

  if (in_length == 0)
  {
    // synchronize to subpacket boundary
    wb.length = 0;
    work_buffer_arrival_timestamp_us_ = 0;
  }
  else
  {
    if (wb.length == 0)
      work_buffer_arrival_timestamp_us_ = arrival_timestamp_us;

    DepthSubPacketFooter* footer = 0;
    bool footer_found = false;

    if (wb.length + in_length == wb.capacity + sizeof(DepthSubPacketFooter))
    {
      in_length -= sizeof(DepthSubPacketFooter);
      footer = reinterpret_cast<DepthSubPacketFooter*>(&buffer[in_length]);
      footer_found = true;
    }

    if (wb.length + in_length > wb.capacity)
    {
      LOG_DEBUG << "subpacket too large";
      wb.length = 0;
      work_buffer_arrival_timestamp_us_ = 0;
      return;
    }

    memcpy(wb.data + wb.length, buffer, in_length);
    wb.length += in_length;

    if (footer_found)
    {
      if (footer->length != wb.length)
      {
        LOG_DEBUG << "image data too short!";
      }
      else if (footer->subsequence >= 10)
      {
        // A packet has exactly 10 subsequences (see the 0x3ff completeness
        // mask). A corrupted footer with a larger value would shift out of
        // the mask and index far outside the front buffer.
        LOG_DEBUG << "invalid subsequence number " << footer->subsequence;
      }
      else
      {
        if (!sequence_started_)
        {
          sequence_started_ = true;
          current_sequence_ = footer->sequence;
          current_timestamp_ = footer->timestamp;
          current_arrival_timestamp_us_ = work_buffer_arrival_timestamp_us_;
          copied_subsequence_mask_ = 0;
          last_subsequence_arrival_us_ = 0;
        }
        else if (current_sequence_ != footer->sequence)
        {
          const bool complete = current_subsequence_ == 0x3ff &&
                                copied_subsequence_mask_ == 0x3ff;
          const bool ready = complete && processor_->ready();
          if (assembly_journal_ != NULL && !assembly_journal_failed_)
            recordAssembly(footer->sequence, monotonicTimeMicroseconds(), ready, ready);
          if (complete)
          {
            if (ready)
            {
              DepthPacket& packet = packet_;
              packet.sequence = current_sequence_;
              packet.timestamp = current_timestamp_;
              packet.arrival_timestamp_us = current_arrival_timestamp_us_;
              packet.buffer = packet_.memory->data;
              packet.buffer_length = packet_.memory->capacity;

              processor_->process(packet);
              processor_->allocateBuffer(packet_, buffer_size_);

              processed_packets_++;
              if (processed_packets_ == 0)
                processed_packets_ = current_sequence_;
              const int32_t diff = deviceTimestampDelta(current_sequence_, processed_packets_);
              const int interval = 30;
              if ((current_sequence_ % interval == 0 && diff != 0) || diff >= interval)
              {
                LOG_INFO << diff << " packets were lost";
                // KinectTrace: timestamp the parser's accounting observation, NOT
                // the time the missing packets would have arrived.
                const uint64_t kt_detection_monotonic_us = monotonicTimeMicroseconds();
                LOG_INFO << "KINECTTRACE_USB_LOSS_REPORT"
                         << " event_detection_monotonic_us=" << kt_detection_monotonic_us
                         << " previous_sequence=" << current_sequence_
                         << " next_sequence=" << footer->sequence
                         << " previous_arrival_monotonic_us=" << current_arrival_timestamp_us_
                         << " next_arrival_monotonic_us=" << work_buffer_arrival_timestamp_us_
                         << " reported_lost_packets=" << diff
                         << " observation=periodic_sequence_accounting"
                         << " clock=host_steady_clock";
                processed_packets_ = current_sequence_;
              }
            }
            else
            {
              LOG_DEBUG << "skipping depth packet";
            }
          }
          else
          {
            LOG_DEBUG << "not all subsequences received " << current_subsequence_;
          }

          current_sequence_ = footer->sequence;
          current_subsequence_ = 0;
          copied_subsequence_mask_ = 0;
          last_subsequence_arrival_us_ = 0;
          current_timestamp_ = footer->timestamp;
          current_arrival_timestamp_us_ = work_buffer_arrival_timestamp_us_;
        }

        Buffer& fb = *packet_.memory;

        // set the bit corresponding to the subsequence number to 1
        current_subsequence_ |= 1 << footer->subsequence;

        // 64-bit arithmetic: subsequence * length can overflow 32 bits with
        // a corrupted footer, and the copied range must end inside the
        // front buffer.
        uint64_t offset = static_cast<uint64_t>(footer->subsequence) * footer->length;
        if (offset + footer->length > fb.capacity)
        {
          LOG_DEBUG << "front buffer too short! subsequence number is " << footer->subsequence;
        }
        else
        {
          memcpy(fb.data + offset, wb.data + (wb.length - footer->length), footer->length);
          copied_subsequence_mask_ |= 1u << footer->subsequence;
          last_subsequence_arrival_us_ = work_buffer_arrival_timestamp_us_;
        }
      }

      // reset working buffer
      wb.length = 0;
      work_buffer_arrival_timestamp_us_ = 0;
    }
  }
}

} /* namespace libfreenect2 */
